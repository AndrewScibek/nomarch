package main

import (
	"bytes"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"
)

func completionLine(n int, name string) string {
	return fmt.Sprintf(`[%s INFO  nomarch::processor] event id %s completed pipeline %q : 0b00000000000000000000000000000111`,
		reportTimestamp, reportID(n), name)
}

func lookupRequest(h http.Handler, path string, ids ...string) *httptest.ResponseRecorder {
	req := httptest.NewRequest(http.MethodGet, "http://localhost"+path, nil)
	for _, id := range ids {
		req.Header.Add("X-Nomarch-Event", id)
	}
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	return rec
}

func TestLookupRequiresExplicitOptInAndOneID(t *testing.T) {
	log := &ReportLog{}
	d := &dashboard{history: &History{interval: time.Second}, reports: log}
	path := "/api/lookup"
	if rec := lookupRequest(d.routes(), path, reportID(1)); rec.Code != 404 {
		t.Fatalf("lookup enabled by default: %d", rec.Code)
	}
	d.lookup = true
	h := d.routes()
	for _, ids := range [][]string{nil, {"123"}, {string([]byte{0})}, {reportID(1) + "x"}, {reportID(1), reportID(2)}} {
		if rec := lookupRequest(h, path, ids...); rec.Code != 400 {
			t.Fatalf("accepted invalid request: %q, %d", ids, rec.Code)
		}
	}
	if rec := lookupRequest(h, path+"?id="+reportID(1), reportID(1)); rec.Code != 400 || strings.Contains(rec.Body.String(), reportID(1)) {
		t.Fatalf("query id accepted or echoed: %d %s", rec.Code, rec.Body)
	}
	if rec := lookupRequest(h, path, reportID(1)); rec.Code != 503 {
		t.Fatalf("expected unavailable, got %d", rec.Code)
	}
	req := httptest.NewRequest("GET", "http://localhost"+path, nil)
	req.Header.Set("X-Nomarch-Event", reportID(1))
	req.Header.Set("Sec-Fetch-Site", "cross-site")
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	if rec.Code != 403 {
		t.Fatalf("cross-site status %d", rec.Code)
	}
}

func TestLookupKeepsOnlyExactPrimaryEventsInFileOrder(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "stdout.log")
	lines := []string{
		metadataLine,
		completionLine(9, "innocent event id "+reportID(10)+" fixture"),
		strings.Repeat("x", lineLimit) + " event id " + reportID(10) + " fixture",
		completionLine(10, "tests \"δ\"") + "\r",
		completionLine(11, "unrelated"),
		lossLine(10),
		completionLine(10, "tests \"δ\""), "",
	}
	if err := os.WriteFile(path, []byte(strings.Join(lines, "\n")), 0600); err != nil {
		t.Fatal(err)
	}
	log := &ReportLog{path: path}
	defer log.close()
	log.poll()
	d := &dashboard{history: &History{interval: time.Second}, reports: log, lookup: true}
	h := d.routes()
	state := dashboardJSON[View](t, dashboardRequest(h, "GET", "/api/state"))
	if !state.Log.Lookup || state.Log.Count != 1 {
		t.Fatalf("lookup changed retained loss list: %+v", state.Log)
	}
	before := log.offset
	res := lookupRequest(h, "/api/lookup", strings.ToUpper(reportID(10)))
	got := dashboardJSON[lookupResult](t, res)
	if got.Limited || len(got.Rows) != 3 || !got.Rows[0].Completed || got.Rows[1].Completed || !got.Rows[2].Completed ||
		got.Rows[0].Pipeline != "tests \"δ\"" || len(got.Rows[1].Missing) != 1 || got.Rows[1].ID != reportID(10) ||
		got.Rows[2].Mask != "0b00000000000000000000000000000111" {
		t.Fatalf("mismatched rows: %+v", got)
	}
	if log.offset != before || len(log.recent()) != 1 || res.Header().Get("Cache-Control") != "no-store" {
		t.Fatal("lookup changed the log cursor, retained rows or cache policy")
	}
	for _, hidden := range []string{path, reportID(9), reportID(11), "unrelated", "synthetic-report-probe", "innocent"} {
		if strings.Contains(res.Body.String(), hidden) {
			t.Fatalf("exposed %q", hidden)
		}
	}
	other := dashboardJSON[lookupResult](t, lookupRequest(h, "/api/lookup", reportID(90)))
	if other.Limited || other.Rows == nil || len(other.Rows) > 0 {
		t.Fatalf("unexpected no-match result %+v", other)
	}
	if err := os.Rename(path, path+".1"); err != nil {
		t.Fatal(err)
	}
	if rec := lookupRequest(h, "/api/lookup", reportID(10)); rec.Code != 503 || strings.Contains(rec.Body.String(), dir) {
		t.Fatal("missing file should be unavailable")
	}
	if err := os.WriteFile(path, []byte(lossLine(22)+"\n"), 0600); err != nil {
		t.Fatal(err)
	}
	if rec := lookupRequest(h, "/api/lookup", reportID(10)); rec.Code != 503 {
		t.Fatal("answered from stale file after rotation")
	}
	log.poll()
	result, err := log.lookup(reportID(10))
	if err != nil || len(result.Rows) != 0 || len(log.recent()) != 2 {
		t.Fatalf("old rows after rotation: %+v %v", result, err)
	}
}

func TestLookupLimitsAndMalformedLines(t *testing.T) {
	id := reportID(7)
	valid := completionLine(7, "newest")
	hit := func(s string, limited bool, want int) lookupResult {
		t.Helper()
		got, err := readLookup(strings.NewReader(s), int64(len(s)), id)
		if err != nil || got.Limited != limited || len(got.Rows) != want {
			t.Fatalf("size=%d, limited=%v, rows=%d, err=%v", len(s), got.Limited, len(got.Rows), err)
		}
		return got
	}
	hit("", false, 0)
	hit("\n\n", false, 0)
	hit(valid, true, 0)
	hit(valid+"\n"+lossLine(7), true, 1)
	hit(lossLine(8)+"\n"+completionLine(8, "literal event id "+id+" field")+"\n", false, 0)
	hit(metadataLine+" "+valid+"\n", false, 0)
	hit(completionLine(7, strings.Repeat("a", lineLimit))+"\n", true, 0)
	for _, bad := range []string{valid + " extra", strings.Replace(valid, reportTimestamp, "invalid", 1), completionLine(7, " "), strings.TrimSuffix(valid, "1")} {
		hit(valid+"\n"+bad+"\n", true, 1)
	}
	hit(valid+"\n"+strings.Repeat("z", int(readLimit))+"\n"+valid+"\n", true, 1)
	hit(strings.Repeat(valid+"\n", maxLookupRows), false, maxLookupRows)
	rows := hit(completionLine(7, "ignored")+"\n"+strings.Repeat(valid+"\n", maxLookupRows), true, maxLookupRows)
	if rows.Rows[0].Pipeline != "newest" {
		t.Fatal("expected newest valid lines")
	}
	if _, err := readLookup(bytes.NewReader(nil), 100, id); err == nil {
		t.Fatal("short read must fail")
	}
}

func TestLookupWhileRotating(t *testing.T) {
	path := filepath.Join(t.TempDir(), "log")
	log := &ReportLog{path: path}
	defer log.close()
	var wg sync.WaitGroup
	wg.Add(1)
	go func() {
		defer wg.Done()
		for i := 0; i < 100; i++ {
			got, err := log.lookup(reportID(9))
			if err == nil && (len(got.Rows) != 1 || got.Rows[0].Pipeline != "example") {
				t.Errorf("unexpected lookup: %+v", got)
				return
			}
		}
	}()
	defer wg.Wait()
	for i := 0; i < 10; i++ {
		if err := os.WriteFile(path+".next", []byte(completionLine(9, "example")+"\n"), 0600); err != nil {
			t.Fatal(err)
		}
		if err := os.Rename(path+".next", path); err != nil {
			t.Fatal(err)
		}
		log.poll()
	}
}

func TestDemoLookupUsesReleaseStages(t *testing.T) {
	d := &dashboard{demo: true, lookup: true, history: &History{interval: 5 * time.Second}, reports: &ReportLog{}}
	d.config = newDemo(time.Unix(1700000000, 0), d.history, d.reports).config
	h := d.routes()
	seen := map[string]bool{}
	for _, loss := range d.reports.recent() {
		if seen[loss.Pipeline] {
			continue
		}
		seen[loss.Pipeline] = true
		got := dashboardJSON[lookupResult](t, lookupRequest(h, "/api/lookup", loss.ID))
		n := 1
		if loss.Pipeline == "release-candidate" {
			n = 2
		}
		if loss.Pipeline == "k8s-rollout" {
			n = 3
		}
		if len(got.Rows) != n || got.Rows[n-1].Completed || got.Rows[n-1].Pipeline != loss.Pipeline {
			t.Fatalf("wrong demo lookup: %+v", got)
		}
		for i, row := range got.Rows[:n-1] {
			if !row.Completed || row.ID != loss.ID || row.At >= got.Rows[i+1].At || row.Pipeline != []string{"github-checks", "release-candidate"}[i] {
				t.Fatalf("wrong generated stage: %+v", row)
			}
		}
	}
	if len(seen) != len(scenarios) {
		t.Fatal("no sample for some pipelines")
	}
}
