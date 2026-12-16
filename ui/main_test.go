package main

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

func dashboardRequest(handler http.Handler, method, path string) *httptest.ResponseRecorder {
	req := httptest.NewRequest(method, "http://localhost"+path, nil)
	rec := httptest.NewRecorder()
	handler.ServeHTTP(rec, req)
	return rec
}

func dashboardJSON[T any](t *testing.T, rec *httptest.ResponseRecorder) T {
	t.Helper()
	var value T
	if rec.Code != http.StatusOK || !strings.HasPrefix(rec.Header().Get("Content-Type"), "application/json") {
		t.Fatalf("expected 200 JSON, got %d %v: %s", rec.Code, rec.Header(), rec.Body)
	}
	if err := json.Unmarshal(rec.Body.Bytes(), &value); err != nil {
		t.Fatal(err)
	}
	return value
}

func TestDashboardDemoRangesAndPipelineSelection(t *testing.T) {
	now := time.Unix(1700000000, 0)
	d := dashboard{demo: true, history: &History{interval: 5 * time.Second}, reports: &ReportLog{}}
	d.config = newDemo(now, d.history, d.reports).config
	handler := d.routes()

	for _, tc := range []struct {
		path   string
		window time.Duration
	}{
		{"/api/state", 15 * time.Minute},
		{"/api/state?range=5m", 5 * time.Minute},
		{"/api/state?range=15m", 15 * time.Minute},
		{"/api/state?range=1h", time.Hour},
	} {
		t.Run(tc.path, func(t *testing.T) {
			v := dashboardJSON[View](t, dashboardRequest(handler, http.MethodGet, tc.path))
			if !v.Demo || v.Version != "demo" || v.At != now.UnixMilli() ||
				v.Range != tc.window.Milliseconds() || v.Interval != d.history.interval.Milliseconds() {
				t.Fatalf("wrong demo state: demo=%t version=%q at=%d range=%d interval=%d",
					v.Demo, v.Version, v.At, v.Range, v.Interval)
			}
			if want := int(tc.window / d.history.interval); len(v.Points) != want ||
				len(v.Pipelines) != len(d.config) || v.Summary.Added == 0 {
				t.Errorf("points=%d want %d, pipelines=%d, added=%d",
					len(v.Points), want, len(v.Pipelines), v.Summary.Added)
			}
		})
	}

	v := dashboardJSON[View](t, dashboardRequest(handler, http.MethodGet, "/api/state?pipeline=saas-export"))
	if v.Selected != "saas-export" || len(v.Pipelines) != len(d.config) {
		t.Fatalf("unexpected selected pipeline %q across %d rows", v.Selected, len(v.Pipelines))
	}
	var selected Row
	for _, p := range v.Pipelines {
		if p.Name == v.Selected {
			selected = p
			break
		}
	}
	if selected.Definition == nil || selected.Definition.Name != v.Selected ||
		selected.Counters != v.Summary.Counters || selected.Tracked != v.Summary.Tracked {
		t.Fatalf("selected row does not match the filtered summary: %+v", selected)
	}
	reports := dashboardJSON[[]Report](t, dashboardRequest(handler, http.MethodGet, "/api/reports"))
	if !v.Log.Enabled || len(reports) == 0 || v.Log.Count != len(reports) {
		t.Errorf("demo reports missing: log=%+v reports=%d", v.Log, len(reports))
	}

	for _, tc := range []struct {
		path string
		code int
	}{
		{"/api/state?range=24h", http.StatusBadRequest},
		{"/api/state?pipeline=not-configured", http.StatusNotFound},
	} {
		rec := dashboardRequest(handler, http.MethodGet, tc.path)
		if rec.Code != tc.code {
			t.Errorf("GET %s = %d, want %d: %s", tc.path, rec.Code, tc.code, rec.Body)
		}
	}
}

func TestDashboardLiveSnapshotPrivacy(t *testing.T) {
	var requests atomic.Int64
	var fail atomic.Bool
	const privateFailure = "test-only-private-upstream-response"
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		requests.Add(1)
		if r.Method != http.MethodGet {
			t.Errorf("upstream state changed with %s %s", r.Method, r.URL.Path)
		}
		switch r.URL.Path {
		case "/":
			fmt.Fprint(w, `{"status":"pass","version":"v0.1.0","service_id":"nomarch"}`)
		case "/metrics":
			if fail.Load() {
				http.Error(w, privateFailure, http.StatusServiceUnavailable)
				return
			}
			fmt.Fprint(w, validScrape)
		default:
			t.Errorf("unexpected upstream path %s", r.URL.Path)
			http.NotFound(w, r)
		}
	}))
	t.Cleanup(upstream.Close)
	source, err := NewLive(upstream.URL, time.Second)
	if err != nil {
		t.Fatal(err)
	}

	dir := t.TempDir()
	configPath := filepath.Join(dir, "private-config.json")
	name, err := json.Marshal(scrapePipeline)
	if err != nil {
		t.Fatal(err)
	}
	configFile := strings.Replace(reportTestConfig, `"name":"orders"`, `"name":`+string(name), 1)
	writeReportFixture(t, configPath, configFile)
	config, err := definitions(configPath)
	if err != nil {
		t.Fatal(err)
	}
	reportPath := filepath.Join(dir, "private-reports.log")
	reportFile := metadataLine + "\n" + lossLine(1) + "\n"
	writeReportFixture(t, reportPath, reportFile)
	d := dashboard{history: &History{interval: 5 * time.Second}, reports: &ReportLog{path: reportPath}, config: config}
	t.Cleanup(d.reports.close)
	d.reports.poll()

	at := time.Unix(1700000000, 0)
	reading, err := source.Read(context.Background(), at)
	if err != nil {
		t.Fatal(err)
	}
	d.history.record(at, reading, nil)
	next := at.Add(d.history.interval)
	fail.Store(true)
	reading, err = source.Read(context.Background(), next)
	if err == nil {
		t.Fatal("HTTP 503 was treated as a successful scrape")
	}
	d.history.record(next, reading, err)

	newLine := lossLine(2) + "\n"
	appendReportFixture(t, reportPath, newLine)
	before := requests.Load()
	handler := d.routes()
	stateResponse := dashboardRequest(handler, http.MethodGet, "/api/state?pipeline="+url.QueryEscape(scrapePipeline)+"&url="+url.QueryEscape(upstream.URL))
	v := dashboardJSON[View](t, stateResponse)
	if v.Demo || v.At != at.UnixMilli() || v.Attempt != next.UnixMilli() ||
		v.Version != "v0.1.0" || v.Problem == "" || v.Summary.Tracked != 16 {
		t.Fatalf("failed scrape did not keep the last live sample: %+v", v)
	}
	if v.Selected != scrapePipeline || len(v.Pipelines) != 1 || v.Pipelines[0].Definition == nil || v.Pipelines[0].Definition.Window != 15 {
		t.Fatalf("expected the live pipeline and its allowlisted configuration: %+v", v.Pipelines)
	}
	reportsResponse := dashboardRequest(handler, http.MethodGet, "/api/reports")
	reports := dashboardJSON[[]Report](t, reportsResponse)
	if v.Log.Count != 1 || len(reports) != 1 || reports[0].ID != reportID(1) || reports[0].Pipeline != scrapePipeline {
		t.Fatalf("unexpected cached reports: log=%+v reports=%+v", v.Log, reports)
	}
	for _, rec := range []*httptest.ResponseRecorder{stateResponse, reportsResponse} {
		for _, private := range []string{configPath, reportPath, upstream.URL, "test-only-private", "synthetic-report-probe"} {
			if strings.Contains(rec.Body.String(), private) {
				t.Errorf("HTTP response exposed %q", private)
			}
		}
	}
	for _, file := range []struct{ path, want string }{{configPath, configFile}, {reportPath, reportFile + newLine}} {
		got, err := os.ReadFile(file.path)
		if err != nil || string(got) != file.want {
			t.Errorf("dashboard changed %s: %v", filepath.Base(file.path), err)
		}
	}
	if got := requests.Load(); got != before {
		t.Errorf("dashboard HTTP requests contacted upstream %d times", got-before)
	}
}

func TestDashboardRoutesAndPrivacyHeaders(t *testing.T) {
	d := dashboard{history: &History{interval: 5 * time.Second}, reports: &ReportLog{}}
	handler := d.routes()
	for _, tc := range []struct {
		method, path, host, fetchSite string
		status                        int
	}{
		{http.MethodGet, "/healthz", "localhost:18082", "", http.StatusOK},
		{http.MethodGet, "/api/state", "127.0.0.1", "same-origin", http.StatusOK},
		{http.MethodHead, "/api/state", "[::1]:18082", "", http.StatusOK},
		{http.MethodGet, "/api/state", "dashboard.example", "", http.StatusForbidden},
		{http.MethodGet, "/api/reports", "localhost", "cross-site", http.StatusForbidden},
		{http.MethodPost, "/api/state", "localhost", "", http.StatusMethodNotAllowed},
		{http.MethodPut, "/api/reports", "localhost", "", http.StatusMethodNotAllowed},
		{http.MethodDelete, "/healthz", "localhost", "", http.StatusMethodNotAllowed},
		{http.MethodPost, "/events", "localhost", "", http.StatusNotFound},
		{http.MethodGet, "/config.json", "localhost", "", http.StatusNotFound},
		{http.MethodGet, "/api/unknown", "localhost", "", http.StatusNotFound},
	} {
		t.Run(tc.method+" "+tc.host+tc.path, func(t *testing.T) {
			r := httptest.NewRequest(tc.method, "http://localhost"+tc.path, nil)
			r.Host = tc.host
			if tc.fetchSite != "" {
				r.Header.Set("Sec-Fetch-Site", tc.fetchSite)
			}
			rec := httptest.NewRecorder()
			handler.ServeHTTP(rec, r)
			if rec.Code != tc.status {
				t.Errorf("status = %d, want %d: %s", rec.Code, tc.status, rec.Body)
			}
			for key, want := range map[string]string{
				"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
				"Referrer-Policy": "no-referrer", "Cross-Origin-Resource-Policy": "same-origin",
			} {
				if got := rec.Header().Get(key); got != want {
					t.Errorf("%s = %q, want %q", key, got, want)
				}
			}
			if !strings.Contains(rec.Header().Get("Content-Security-Policy"), "frame-ancestors 'none'") ||
				rec.Header().Get("Access-Control-Allow-Origin") != "" {
				t.Errorf("unexpected cross-origin access policy: %v", rec.Header())
			}
		})
	}
	health := dashboardJSON[map[string]string](t, dashboardRequest(handler, http.MethodGet, "/healthz"))
	if health["status"] != "up" {
		t.Errorf("unexpected health response: %v", health)
	}
}

func TestDashboardEmbeddedAssets(t *testing.T) {
	d := dashboard{history: &History{}, reports: &ReportLog{}}
	handler := d.routes()
	for _, tc := range []struct {
		path, mediaType string
	}{
		{"/", "text/html"},
		{"/app.js", "javascript"},
		{"/chart.js", "javascript"},
		{"/timings.js", "javascript"},
		{"/reports.js", "javascript"},
		{"/map.js", "javascript"},
		{"/styles.css", "text/css"},
		{"/favicon.svg", "image/svg+xml"},
	} {
		t.Run(tc.path, func(t *testing.T) {
			rec := dashboardRequest(handler, http.MethodGet, tc.path)
			if rec.Code != http.StatusOK || !strings.Contains(rec.Header().Get("Content-Type"), tc.mediaType) || rec.Body.Len() == 0 {
				t.Fatalf("wrong asset response: %d %v, %d bytes", rec.Code, rec.Header(), rec.Body.Len())
			}
			if tc.path == "/" {
				for _, asset := range []string{"app.js", "styles.css", "favicon.svg"} {
					if !strings.Contains(rec.Body.String(), asset) {
						t.Errorf("HTML does not link %s", asset)
					}
				}
			}
		})
	}
}

func TestExampleAssetsOnlyInDemo(t *testing.T) {
	for _, demo := range []bool{false, true} {
		d := dashboard{demo: demo, history: &History{}, reports: &ReportLog{}}
		handler := d.routes()
		for path, contentType := range map[string]string{"/examples.css": "text/css", "/examples.js": "javascript"} {
			rec := dashboardRequest(handler, http.MethodGet, path)
			if !demo {
				if rec.Code != http.StatusNotFound {
					t.Errorf("live dashboard served %s with status %d", path, rec.Code)
				}
				continue
			}
			if rec.Code != http.StatusOK || !strings.Contains(rec.Header().Get("Content-Type"), contentType) || rec.Body.Len() == 0 {
				t.Errorf("missing demo asset %s, status %d", path, rec.Code)
			}
		}
	}
}

func TestDashboardRunValidatesSettings(t *testing.T) {
	t.Setenv("NOMARCH_URL", "")
	for _, tc := range []struct {
		name string
		opts options
		want string
	}{
		{"short interval", options{listen: "127.0.0.1:0", interval: time.Second}, "sample interval"},
		{"long interval", options{listen: "127.0.0.1:0", interval: time.Minute + time.Second}, "sample interval"},
		{"public listener", options{listen: "0.0.0.0:0", interval: 5 * time.Second}, "loopback address"},
		{"missing port", options{listen: "127.0.0.1", interval: 5 * time.Second}, "loopback address"},
		{"demo source", options{demo: true, address: "http://127.0.0.1:1", listen: "127.0.0.1:0", interval: 5 * time.Second}, "use -demo on its own"},
		{"demo config", options{demo: true, config: "config.json", listen: "127.0.0.1:0", interval: 5 * time.Second}, "use -demo on its own"},
		{"demo reports", options{demo: true, reports: "reports.log", listen: "127.0.0.1:0", interval: 5 * time.Second}, "use -demo on its own"},
		{"missing upstream", options{listen: "127.0.0.1:0", interval: 5 * time.Second}, "provide -nomarch"},
		{"lookup without log", options{lookup: true, listen: "127.0.0.1:0", interval: 5 * time.Second}, "use -lookup"},
		{"invalid upstream", options{address: "file:///nomarch", listen: "127.0.0.1:0", interval: 5 * time.Second}, "http(s) Nomarch address"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			ctx, cancel := context.WithCancel(context.Background())
			cancel()
			err := run(ctx, tc.opts)
			if err == nil || !strings.Contains(err.Error(), tc.want) {
				t.Errorf("run() = %v, want error containing %q", err, tc.want)
			}
		})
	}
	t.Setenv("NOMARCH_URL", "file:///nomarch")
	t.Run("invalid environment upstream", func(t *testing.T) {
		ctx, cancel := context.WithCancel(context.Background())
		cancel()
		opts := options{listen: "127.0.0.1:0", interval: 5 * time.Second}
		if err := run(ctx, opts); err == nil || !strings.Contains(err.Error(), "http(s) Nomarch address") {
			t.Errorf("run() = %v, want invalid NOMARCH_URL error", err)
		}
	})
	for _, interval := range []time.Duration{2 * time.Second, time.Minute} {
		t.Run("demo interval "+interval.String(), func(t *testing.T) {
			ctx, cancel := context.WithCancel(context.Background())
			cancel()
			opts := options{demo: true, listen: "127.0.0.1:0", interval: interval}
			if err := run(ctx, opts); err != nil {
				t.Fatalf("demo startup and cancellation failed: %v", err)
			}
		})
	}
}
