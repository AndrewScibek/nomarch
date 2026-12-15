package main

import (
	"encoding/json"
	"errors"
	"math"
	"net/http"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func testBatch(quick, finite, count uint64) Histogram {
	return Histogram{
		Bounds: []float64{.001, .005}, Cumulative: []uint64{quick, finite}, Count: count,
	}
}

func checkP95(t *testing.T, stats Stats, want float64, above bool) {
	t.Helper()
	if stats.P95 == nil {
		t.Fatal("p95 is missing")
	}
	if got := *stats.P95; !(math.Abs(got-want) <= 1e-12) || stats.Above != above {
		t.Fatalf("p95 = %g (above = %t), want %g (above = %t)", got, stats.Above, want, above)
	}
}

func TestHistoryConfigMatchingDoesNotExposeUnseenDefinitions(t *testing.T) {
	path := filepath.Join(t.TempDir(), "private-config.json")
	content := strings.Replace(reportTestConfig, `"pipelines":[`, `"pipelines":[
		{"name":"config-only-private","max_seconds_to_reach_end":8,
		"services":[{"name":"config-only-secret-service","required":true,"children":[]}]},`, 1)
	writeReportFixture(t, path, content)
	config, err := definitions(path)
	if err != nil {
		t.Fatal(err)
	}
	h := &History{interval: 5 * time.Second}
	d := dashboard{history: h, reports: &ReportLog{}, config: config}
	handler := d.routes()
	assertNoConfigCount := func() {
		t.Helper()
		rec := dashboardRequest(handler, http.MethodGet, "/api/state")
		v := dashboardJSON[map[string]json.RawMessage](t, rec)
		if _, ok := v["configured"]; ok {
			t.Errorf("unexpected config count without a comparable snapshot: %s", rec.Body)
		}
	}
	assertNoConfigCount()
	at := time.Unix(1700000000, 0)
	h.record(at, &Reading{At: at, Version: "live-version", Pipelines: map[string]*Pipeline{
		"orders": {}, "live-only": {},
	}}, nil)
	for _, pathAndFilter := range []string{"/api/state", "/api/state?pipeline=live-only", "/api/state?pipeline=orders"} {
		rec := dashboardRequest(handler, http.MethodGet, pathAndFilter)
		v := dashboardJSON[View](t, rec)
		if v.Configured != 2 || v.Version != "live-version" || len(v.Pipelines) != 2 ||
			v.Pipelines[0].Name != "live-only" || v.Pipelines[0].Definition != nil ||
			v.Pipelines[1].Name != "orders" || v.Pipelines[1].Definition == nil || v.Pipelines[1].Definition.Window != 15 {
			t.Fatalf("wrong configuration match counts or rows: configured=%d pipelines=%+v", v.Configured, v.Pipelines)
		}
		for _, private := range []string{"config-only-", "test-only-private", "synthetic-config", path} {
			if strings.Contains(rec.Body.String(), private) {
				t.Errorf("state leaked config data %q", private)
			}
		}
	}
	rec := dashboardRequest(handler, http.MethodGet, "/api/state?pipeline=config-only-private")
	if rec.Code != http.StatusNotFound || strings.Contains(rec.Body.String(), "config-only-private") {
		t.Errorf("an unmatched config name could be queried: %d %s", rec.Code, rec.Body)
	}
	d.config = nil
	assertNoConfigCount()
}

func TestHistoryTotalsByWindowAndSelection(t *testing.T) {
	h := History{interval: 5 * time.Second}
	start := time.Unix(1700000000, 0)
	rss := uint64(4096)
	alpha := []*Pipeline{
		{Counters: Counters{Added: 100, Updated: 20, Completed: 40, Incomplete: 5, QueueFull: 1, LimitRejected: 2}, Tracked: 9, Queued: 7, Batch: testBatch(80, 100, 100)},
		{Counters: Counters{Added: 110, Updated: 22, Completed: 42, Incomplete: 5, QueueFull: 1, LimitRejected: 3, Unavailable: 1}, Tracked: 8, Queued: 1, Batch: testBatch(98, 119, 120)},
		{Counters: Counters{Added: 130, Updated: 25, Completed: 47, Incomplete: 7, QueueFull: 2, LimitRejected: 4, Unavailable: 1}, Tracked: 4, Queued: 2, Batch: testBatch(117, 139, 140)},
	}
	zebra := []*Pipeline{
		{Counters: Counters{Added: 200, Updated: 40, Completed: 80, Incomplete: 9, QueueFull: 1, LimitRejected: 2, Unavailable: 1}, Tracked: 21, Queued: 6, Batch: testBatch(150, 200, 200)},
		{Counters: Counters{Added: 204, Updated: 48, Completed: 83, Incomplete: 10, QueueFull: 2, LimitRejected: 2, Unavailable: 1}, Tracked: 25, Queued: 4, Batch: testBatch(159, 210, 210)},
		{Counters: Counters{Added: 211, Updated: 52, Completed: 85, Incomplete: 13, QueueFull: 2, LimitRejected: 4, Unavailable: 2}, Tracked: 17, Queued: 3, Batch: testBatch(167, 220, 220)},
	}
	for i, cpu := range []float64{2, 3.5, 5.5} {
		at := start.Add(time.Duration(i) * h.interval)
		h.record(at, &Reading{
			At: at, Version: "v0.1.0", Started: 1700000000, CPU: &cpu, RSS: &rss,
			Pipelines: map[string]*Pipeline{"zebra": zebra[i], "alpha": alpha[i]},
		}, nil)
	}
	definition := &Definition{Name: "alpha", Window: 60}
	window := 10 * time.Second
	v := h.view(window, "unknown", map[string]*Definition{"alpha": definition}, true)
	if v.Selected != "" || len(v.Pipelines) != 2 || v.Pipelines[0].Name != "alpha" ||
		v.Pipelines[0].Definition != definition || v.Pipelines[1].Name != "zebra" {
		t.Fatalf("unexpected fallback selection and rows: %q, %+v", v.Selected, v.Pipelines)
	}
	if v.Gaps != 0 || v.Cores == nil || *v.Cores != .4 || v.RSS == nil || *v.RSS != 4096 ||
		v.Summary.Tracked != 21 || v.Summary.Queued != 5 {
		t.Errorf("wrong gauges or gap count: %+v", v)
	}
	want := Counters{Added: 41, Updated: 17, Completed: 12, Incomplete: 6, QueueFull: 2, LimitRejected: 4, Unavailable: 2}
	if v.Summary.Counters != want || v.Summary.Seconds != 10 || v.Summary.Rate != 5.8 ||
		v.Summary.CompleteRate != 1.2 || v.Summary.Batches != 60 {
		t.Errorf("unexpected 10-second summary: %+v", v.Summary)
	}
	if len(v.Points) != 2 {
		t.Fatalf("chart has %d points, want 2", len(v.Points))
	}
	for i, want := range []Point{
		{Time: start.Add(5 * time.Second).UnixMilli(), Rate: 4.8, CompleteRate: 1, Incomplete: 1, Rejected: 3},
		{Time: start.Add(10 * time.Second).UnixMilli(), Rate: 6.8, CompleteRate: 1.4, Incomplete: 5, Rejected: 5},
	} {
		if got := v.Points[i]; got != want {
			t.Errorf("point %d = %+v, want %+v", i, got, want)
		}
	}
	checkP95(t, v.Summary, .0034, false)

	current := h.view(5*time.Second, "", nil, true)
	total := alpha[2].Counters
	total.add(zebra[2].Counters)
	if v.Lifetime != (Totals{Counters: total, Batches: 360}) || current.Lifetime != v.Lifetime {
		t.Errorf("cumulative totals changed with the range: %+v, %+v", v.Lifetime, current.Lifetime)
	}
	if len(current.Points) != 1 || current.Points[0] != v.Points[1] ||
		current.Summary.checkins() != 34 || current.Summary.Rate != 6.8 || current.Summary.Completed != 7 {
		t.Errorf("unexpected 5-second view: %+v", current)
	}
	selected := h.view(window, "alpha", nil, true)
	if selected.Lifetime != (Totals{Counters: alpha[2].Counters, Batches: 140}) {
		t.Errorf("cumulative selection included the wrong counters: %+v", selected.Lifetime)
	}
	if selected.Selected != "alpha" || selected.Summary.Counters != selected.Pipelines[0].Counters ||
		selected.Summary.checkins() != 35 || selected.Summary.Tracked != 4 || selected.Summary.Queued != 2 ||
		selected.Summary.Rate != 3.5 || selected.Summary.Batches != 40 || selected.Pipelines[1].Rate != 2.3 {
		t.Errorf("wrong selected summary or pipeline rows: %+v", selected)
	}
	checkP95(t, selected.Summary, .003, false)
}

func TestHistorySkipsOutagesRestartsAndSlowScrapes(t *testing.T) {
	h := History{interval: 5 * time.Second}
	start := time.Unix(1700000000, 0)
	at := func(seconds int) time.Time { return start.Add(time.Duration(seconds) * time.Second) }
	record := func(seconds int, process float64, n uint64) {
		h.record(at(seconds), &Reading{
			At: at(seconds), Started: process,
			Pipelines: map[string]*Pipeline{"orders": {Counters: Counters{Added: n}, Batch: testBatch(n/2, n, n)}},
		}, nil)
	}
	record(0, 1000, 100)
	initial := h.view(time.Minute, "", nil, true)
	if initial.Lifetime.Added != 100 || initial.Lifetime.Batches != 100 ||
		initial.Summary.Added != 0 || initial.Summary.Batches != 0 || initial.Summary.Seconds != 0 {
		t.Fatalf("first scrape confused prior traffic with observed traffic: %+v", initial)
	}
	record(5, 1000, 115)
	h.record(at(10), nil, errors.New("scrape failed"))
	failed := h.view(time.Minute, "", nil, true)
	if failed.At != at(5).UnixMilli() || failed.Attempt != at(10).UnixMilli() ||
		failed.Problem != "scrape failed" || failed.Summary.Added != 15 || failed.Lifetime.Added != 115 {
		t.Fatalf("failed scrape lost valid history or status: %+v", failed)
	}

	record(15, 1000, 150)
	record(20, 1000, 155)
	record(25, 1100, 157)
	if after := h.view(time.Minute, "", nil, true); after.Lifetime.Added != 157 || after.Lifetime.Batches != 157 {
		t.Fatalf("restart should use only the new process counters: %+v", after.Lifetime)
	}
	record(30, 1100, 160)
	record(45, 1100, 180)
	v := h.view(time.Minute, "", nil, true)
	if v.Problem != "" || v.At != at(45).UnixMilli() || v.Gaps != 3 ||
		v.Summary.Added != 23 || v.Summary.Seconds != 15 || len(v.Points) != 6 {
		t.Fatalf("wrong gap count or totals after recovery: %+v", v)
	}
	for i, rate := range []float64{3, 0, 1, 0, .6, 0} {
		if got := v.Points[i]; got.Gap != (i%2 == 1) || got.Rate != rate {
			t.Errorf("unexpected point %d: %+v", i, got)
		}
	}
}

func TestHistoryCounterResetOnlyAffectsSelectedPipeline(t *testing.T) {
	h := History{interval: 5 * time.Second}
	start := time.Unix(1700000000, 0)
	for i, resetCount := range []uint64{100, 3, 7} {
		at := start.Add(time.Duration(i) * h.interval)
		count := uint64(100 + 10*i)
		h.record(at, &Reading{
			At: at,
			Pipelines: map[string]*Pipeline{
				"healthy": {Counters: Counters{Added: count}, Batch: testBatch(count, count, count)},
				"reset":   {Counters: Counters{Added: resetCount}, Batch: testBatch(count, count, count)},
			},
		}, nil)
	}
	all := h.view(time.Minute, "", nil, true)
	if all.Gaps != 1 || all.Summary.Added != 14 || all.Summary.Seconds != 5 ||
		len(all.Points) != 2 || !all.Points[0].Gap || all.Points[1].Gap {
		t.Errorf("aggregate kept a partial interval across counter reset: %+v", all)
	}
	healthy := h.view(time.Minute, "healthy", nil, true)
	if healthy.Gaps != 0 || healthy.Summary.Added != 20 || healthy.Summary.Seconds != 10 {
		t.Errorf("reset hid the healthy pipeline's history: %+v", healthy)
	}
	reset := h.view(time.Minute, "reset", nil, true)
	if reset.Gaps != 1 || reset.Summary.Added != 4 || reset.Summary.Seconds != 5 {
		t.Errorf("bad delta across reset in a selected pipeline: %+v", reset)
	}
}

func TestHistoryRejectsPartialHistogramBeforeAndAfterABadSample(t *testing.T) {
	h := History{interval: 5 * time.Second}
	start := time.Unix(1700000000, 0)
	// The healthy row comes first. Its slow batches fall in intervals
	// where the last row is absent or changes bucket boundaries.
	for i, quick := range []uint64{0, 10, 10, 10, 10, 10, 20, 30} {
		at := start.Add(time.Duration(i) * h.interval)
		n := uint64(i * 10)
		rows := map[string]*Pipeline{
			"healthy": {Counters: Counters{Added: n}, Batch: testBatch(quick, quick, n)},
		}
		if i != 2 {
			m := uint64(i * 2)
			rows["unstable"] = &Pipeline{Counters: Counters{Added: m}, Batch: testBatch(m, m, m)}
			if i == 4 {
				rows["unstable"].Batch.Bounds[0] = .002
			}
		}
		h.record(at, &Reading{At: at, Pipelines: rows}, nil)
	}
	all := h.view(time.Minute, "", nil, true)
	if all.Gaps != 4 || all.Summary.Added != 36 || all.Summary.Batches != 36 ||
		all.Pipelines[0].Batches != 70 || all.Pipelines[1].Batches != 6 {
		t.Fatalf("wrong totals across missing samples or bucket changes: %+v", all)
	}
	checkP95(t, all.Summary, .00095, false)
	checkP95(t, all.Pipelines[0].Stats, .005, true)
	// The first point in this shorter view still needs its out-of-range
	// predecessor to detect that the bounds changed back.
	recent := h.view(12*time.Second, "", nil, true)
	if len(recent.Points) != 3 || !recent.Points[0].Gap || recent.Gaps != 1 || recent.Summary.Batches != 24 {
		t.Fatalf("wrong short-window history: %+v", recent)
	}
	checkP95(t, recent.Summary, .00095, false)
}

func TestHistoryHistogramDeltaCanFallInOpenBucket(t *testing.T) {
	h := History{interval: 5 * time.Second}
	start := time.Unix(1700000000, 0)
	// The original 100 batches were fast. Of the next 10, only eight
	// reached a finite bucket, so the interval p95 is above the last bound.
	for i, batch := range []Histogram{testBatch(90, 100, 100), testBatch(98, 108, 110), testBatch(106, 113, 120)} {
		at := start.Add(time.Duration(i) * h.interval)
		h.record(at, &Reading{At: at, Pipelines: map[string]*Pipeline{"orders": {Batch: batch}}}, nil)
	}
	v := h.view(time.Minute, "", nil, true)
	// Both final cumulative samples are monotonic, but a bucket delta of
	// eight before a bucket delta of five cannot represent observations.
	if v.Gaps != 1 || v.Summary.Seconds != 5 || v.Summary.Batches != 10 {
		t.Fatalf("view counted the impossible histogram delta: %+v", v)
	}
	checkP95(t, v.Summary, .005, true)
}
