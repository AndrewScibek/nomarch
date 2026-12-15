package main

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"net/url"
	"reflect"
	"strconv"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

func TestParseGrafana(t *testing.T) {
	if got, err := parseGrafana(""); got != nil || err != nil {
		t.Errorf("omitted Grafana setting = %v, %v", got, err)
	}
	for _, raw := range []string{
		"/d/uid", "http:///d/uid", "http://127.0.0.1/d/", "http://127.0.0.1/d//slug",
		"ftp://127.0.0.1/d/uid", "javascript:alert(1)", "http://127.0.0.1/home",
		"http://user:password@127.0.0.1/d/uid", "https://127.0.0.1/d/uid#panel",
		"https://127.0.0.1/d/uid%5Cother", "https://127.0.0.1/d/uid%0Aother",
		"https://127.0.0.1/d/uid?orgId=%ZZ", "https://127.0.0.1/d/uid?orgId=1;var-job=x",
		"https://127.0.0.1/d/../login", "https://127.0.0.1/d/%2e%2e/login",
		"https://127.0.0.1/d/uid%2fslug", "https://127.0.0.1:0/d/uid", "https://127.0.0.1:65536/d/uid",
	} {
		t.Run(raw, func(t *testing.T) {
			if got, err := parseGrafana(raw); got != nil || err == nil {
				t.Errorf("invalid dashboard accepted as %v, error=%v", got, err)
			}
		})
	}

	const copied = "https://127.0.0.1:3443/grafana/d/nomarch-main/Traffic?orgId=7&orgId=8" +
		"&var-job=nomarch%20demo&var-instance=node%3A8090&var-instance=discard" +
		"&var-pipeline=stale&from=now-6h&to=now&refresh=5s&viewPanel=1&auth_token=drop"
	got, err := parseGrafana(copied)
	if err != nil {
		t.Fatal(err)
	}
	want := url.Values{"orgId": {"7"}, "var-job": {"nomarch demo"}, "var-instance": {"node:8090"}}
	if got.Scheme != "https" || got.Host != "127.0.0.1:3443" || got.Path != "/grafana/d/nomarch-main/Traffic" ||
		!reflect.DeepEqual(got.Query(), want) {
		t.Errorf("wrong dashboard URL or fixed selectors: %s", got)
	}
}

func TestDashboardGrafanaLinkUsesCachedSelection(t *testing.T) {
	var grafanaRequests atomic.Int32
	grafana := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		grafanaRequests.Add(1)
		http.Error(w, "navigation fixture", http.StatusNotFound)
	}))
	t.Cleanup(grafana.Close)
	raw := grafana.URL + "/grafana/d/nomarch-main/traffic?orgId=4&var-job=nomarch&var-instance=fixture%3A99" +
		"&from=now-1h&to=now&var-pipeline=old&var-region=drop"
	target, err := parseGrafana(raw)
	if err != nil {
		t.Fatal(err)
	}
	original := target.String()
	h := &History{interval: 5 * time.Second}
	d := dashboard{history: h, reports: &ReportLog{}, grafana: target}
	handler := d.routes()
	const pipeline = scrapePipeline + " &from=now&var-job=spoofed?x=#%+$"

	assertLinkAbsent := func() {
		t.Helper()
		rec := dashboardRequest(handler, http.MethodGet, "/api/state")
		body := dashboardJSON[map[string]any](t, rec)
		if _, ok := body["grafana"]; ok {
			t.Fatalf("inactive Grafana setting serialized in %s", rec.Body.String())
		}
	}
	assertLinkAbsent()

	at := time.Unix(1700000000, 123000000)
	h.record(at.Add(-time.Second), nil, errors.New("first scrape failed"))
	assertLinkAbsent()
	h.record(at, &Reading{At: at, Pipelines: map[string]*Pipeline{pipeline: {}, "other": {}}}, nil)
	attempt := at.Add(13 * time.Second)
	h.record(attempt, nil, errors.New("scrape failed"))

	for _, tc := range []struct {
		rangeOption string
		pipeline    string
		window      time.Duration
		want        string
	}{
		{"", "", 15 * time.Minute, "$__all"},
		{"5m", pipeline, 5 * time.Minute, pipeline},
		{"1h", "other", time.Hour, "other"},
	} {
		q := url.Values{
			"range": {tc.rangeOption}, "pipeline": {tc.pipeline}, "from": {"0"}, "to": {"now"},
			"orgId": {"5"}, "var-job": {"spoofed"}, "var-instance": {"spoofed"},
			"grafana": {"javascript:alert(1)"}, "var-pipeline": {"other"},
		}
		v := dashboardJSON[View](t, dashboardRequest(handler, http.MethodGet, "/api/state?"+q.Encode()))
		if v.At != at.UnixMilli() || v.Attempt != attempt.UnixMilli() || v.Problem == "" || v.Selected != tc.pipeline {
			t.Fatalf("last good state or selection lost: %+v", v)
		}
		link, err := url.Parse(v.Grafana)
		if err != nil {
			t.Fatal(err)
		}
		want := url.Values{
			"from":  {strconv.FormatInt(at.Add(-tc.window).UnixMilli(), 10)},
			"to":    {strconv.FormatInt(at.UnixMilli(), 10)},
			"orgId": {"4"}, "var-job": {"nomarch"}, "var-instance": {"fixture:99"},
			"var-pipeline": {tc.want},
		}
		if link.Scheme != target.Scheme || link.Host != target.Host || link.Path != target.Path ||
			link.User != nil || link.Fragment != "" || !reflect.DeepEqual(link.Query(), want) {
			t.Errorf("Grafana link = %s, want fixed dashboard with %v", link, want)
		}
	}

	rec := dashboardRequest(handler, http.MethodGet, "/api/state?pipeline=not-observed")
	if rec.Code != http.StatusNotFound || strings.Contains(rec.Body.String(), "grafana") {
		t.Errorf("unexpected link or response for unknown selection: %d %s", rec.Code, rec.Body)
	}
	if target.String() != original {
		t.Errorf("rendering modified the shared target: %s", target)
	}

	d.demo = true
	assertLinkAbsent()
	d.demo, d.grafana = false, nil
	assertLinkAbsent()
	if got := grafanaRequests.Load(); got != 0 {
		t.Errorf("dashboard contacted Grafana %d times while rendering state", got)
	}
}

func TestGrafanaRunOption(t *testing.T) {
	var scrapeRequests, grafanaRequests atomic.Int32
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	t.Cleanup(cancel)
	grafana := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		grafanaRequests.Add(1)
		w.WriteHeader(http.StatusNoContent)
	}))
	t.Cleanup(grafana.Close)
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/":
			fmt.Fprint(w, "{\"status\":\"pass\",\"service_id\":\"nomarch\"}")
		case "/metrics":
			scrapeRequests.Add(1)
			fmt.Fprint(w, validScrape)
			cancel()
		default:
			http.NotFound(w, r)
		}
	}))
	t.Cleanup(upstream.Close)
	opts := options{listen: "127.0.0.1:0", interval: 2 * time.Second, address: upstream.URL}
	opts.grafana = grafana.URL + "/home"
	if err := run(ctx, opts); err == nil || !strings.Contains(err.Error(), "Grafana dashboard URL") {
		t.Fatalf("invalid setting: run = %v", err)
	}
	opts.grafana = grafana.URL + "/d/uid"
	demo := opts
	demo.demo, demo.address = true, ""
	if err := run(ctx, demo); err == nil || !strings.Contains(err.Error(), "use -demo on its own") {
		t.Fatalf("Grafana in demo mode: run = %v", err)
	}
	if err := run(ctx, opts); err != nil {
		t.Errorf("run with valid Grafana setting failed: %v", err)
	}
	if scrapeRequests.Load() == 0 || grafanaRequests.Load() != 0 {
		t.Errorf("scrapes=%d Grafana requests=%d, want Nomarch scrape only", scrapeRequests.Load(), grafanaRequests.Load())
	}
}
