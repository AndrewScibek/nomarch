package main

import (
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

const versionHeader = "Nomarch-Report-Version"

func readReportVersion(t *testing.T, h http.Handler) (string, []comparedReport) {
	t.Helper()
	reports := dashboardRequest(h, http.MethodGet, "/api/reports")
	rows := dashboardJSON[[]comparedReport](t, reports)
	version := reports.Header().Get(versionHeader)
	if version == "" || reports.Header().Get("Cache-Control") != "no-store" || strings.Contains(reports.Body.String(), version) {
		t.Fatalf("expected versioned no-store list, got %v", reports.Header())
	}
	for _, path := range []string{"/api/state", "/api/state?view=summary&range=5m"} {
		state := dashboardRequest(h, http.MethodGet, path)
		if state.Code != 200 || state.Header().Get(versionHeader) != version ||
			state.Header().Get("Cache-Control") != "no-store" || strings.Contains(state.Body.String(), version) {
			t.Fatalf("inconsistent %s: %v", path, state.Header())
		}
	}
	return version, rows
}

func TestReportVersionFollowsRowsAtTheRetentionLimit(t *testing.T) {
	log := &ReportLog{}
	d := dashboard{history: &History{interval: 5 * time.Second}, reports: log}
	h := d.routes()
	for _, path := range []string{"/api/state", "/api/reports"} {
		if got := dashboardRequest(h, http.MethodGet, path).Header().Get(versionHeader); got != "" {
			t.Fatalf("disabled log sent %q", got)
		}
	}
	log.status("", false)
	empty, rows := readReportVersion(t, h)
	if len(rows) != 0 {
		t.Fatal("empty reader returned rows")
	}
	batch := make([]Report, maxReports)
	for i := range batch {
		batch[i].ID = reportID(i)
	}
	log.add(batch)
	full, rows := readReportVersion(t, h)
	if full == empty || len(rows) != maxReports || rows[0].ID != reportID(maxReports-1) {
		t.Fatal("first full list was missed")
	}
	log.status("file temporarily absent", false)
	log.add(nil)
	if quiet, _ := readReportVersion(t, h); quiet != full {
		t.Fatal("status changes alone must not invalidate the rows")
	}
	log.status("", false)
	log.add([]Report{{ID: reportID(maxReports)}})
	next, rows := readReportVersion(t, h)
	if next == full || len(rows) != maxReports || rows[0].ID != reportID(maxReports) || rows[maxReports-1].ID != reportID(1) {
		t.Fatal("a new row must invalidate the list even when its size stays fixed")
	}
	if restarted, _ := readReportVersion(t, d.routes()); restarted == next {
		t.Fatal("a new UI must not reuse an earlier session's version")
	}
	if got := dashboardRequest(h, http.MethodGet, "/api/state?range=2d").Header().Get(versionHeader); got != "" {
		t.Fatal("an invalid request returned a reusable version")
	}
}

func TestReportVersionIncludesComparisonUpdates(t *testing.T) {
	dir := t.TempDir()
	p := &ReportLog{path: filepath.Join(dir, "primary")}
	c := &comparison{reader: &ReportLog{path: filepath.Join(dir, "other")}}
	t.Cleanup(func() { p.close(); c.reader.close() })
	writeReportFixture(t, p.path, lossLine(1)+"\n")
	writeReportFixture(t, c.reader.path, lossLine(2)+"\n")
	d := dashboard{history: &History{interval: 5 * time.Second}, reports: p, comparison: c}
	h := d.routes()
	p.poll()
	c.poll(p)
	initial, rows := readReportVersion(t, h)
	if len(rows) != 1 || rows[0].Match != nil {
		t.Fatal("unexpected initial match")
	}
	appendReportFixture(t, c.reader.path, lossLine(1)+"\n")
	c.poll(p)
	joined, rows := readReportVersion(t, h)
	if joined == initial || rows[0].Match == nil {
		t.Fatal("missed a match from the other reader")
	}
	c.poll(p)
	if quiet, _ := readReportVersion(t, h); quiet != joined {
		t.Fatal("quiet comparison invalidated the list")
	}
	if err := os.Rename(c.reader.path, c.reader.path+".old"); err != nil {
		t.Fatal(err)
	}
	c.poll(p)
	lost, rows := readReportVersion(t, h)
	if lost == joined || rows[0].Match != nil {
		t.Fatal("stale match after reader failure")
	}
	if err := os.Rename(c.reader.path+".old", c.reader.path); err != nil {
		t.Fatal(err)
	}
	c.poll(p)
	recovered, rows := readReportVersion(t, h)
	if recovered == lost || rows[0].Match == nil {
		t.Fatal("the recovered reader's match was missed")
	}
}
