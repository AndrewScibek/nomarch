package main

import (
	"encoding/json"
	"errors"
	"net/http"
	"reflect"
	"testing"
	"time"
)

func TestTimingSelectionSharesTheP95Intervals(t *testing.T) {
	start := time.Unix(1700000000, 0)
	h := &History{interval: 5 * time.Second}
	d := dashboard{history: h, reports: &ReportLog{}}
	handler := d.routes()
	record := func(step int, a, b Histogram) {
		at := start.Add(time.Duration(step) * h.interval)
		h.record(at, &Reading{At: at, Pipelines: map[string]*Pipeline{
			"signup": {Batch: a}, "webhook": {Batch: b},
		}}, nil)
	}
	state := func(options string) View {
		return dashboardJSON[View](t, dashboardRequest(handler, http.MethodGet, "/api/state?timings=1"+options))
	}
	if state("").Timings != nil {
		t.Fatal("unexpected distribution before the first reading")
	}
	record(0, testBatch(50, 80, 100), testBatch(7, 10, 10))
	if state("").Timings != nil {
		t.Fatal("first sample must not show lifetime counts")
	}
	record(1, testBatch(53, 85, 107), testBatch(8, 13, 14))
	// Only webhook loses history. A partial aggregate would invent a
	// population for the 95th percentile during this interval.
	record(2, testBatch(63, 95, 117), testBatch(1, 1, 1))
	record(3, testBatch(64, 98, 121), testBatch(3, 3, 3))
	check := func(pipeline string, want []uint64, total uint64, seconds float64, gaps int) {
		t.Helper()
		for _, mode := range []string{"full", "summary"} {
			path := "&pipeline=" + pipeline + "&view=" + mode
			v := state(path)
			if v.Timings == nil || !reflect.DeepEqual(v.Timings.UpperSeconds, []float64{.001, .005}) ||
				!reflect.DeepEqual(v.Timings.AtMost, want) || v.Summary.Batches != total ||
				v.Summary.Seconds != seconds || v.Gaps != gaps {
				t.Fatalf("%s: timings %+v, summary %+v, gaps %d", path, v.Timings, v.Summary, v.Gaps)
			}
			if (len(v.Points) == 0) != (mode == "summary") {
				t.Fatal("timings changed the chart selection")
			}
			original := dashboardJSON[View](t, dashboardRequest(handler, http.MethodGet, "/api/state?"+path))
			v.Timings = nil
			if !reflect.DeepEqual(original, v) {
				t.Fatalf("opt-in changed other fields on %s", path)
			}
		}
	}
	check("", []uint64{7, 13}, 17, 10, 1)
	check("signup", []uint64{14, 18}, 21, 15, 0)
	check("webhook", []uint64{3, 5}, 6, 10, 1)
	checkP95(t, state("").Summary, .005, true)
	h.record(start.Add(20*time.Second), nil, errors.New("scrape failed"))
	record(5, testBatch(166, 200, 300), testBatch(22, 25, 35))
	check("", []uint64{7, 13}, 17, 10, 2)
}

func TestTimingViewIsOptInAndPreservesIdleRanges(t *testing.T) {
	start := time.Unix(1700000000, 0)
	h := &History{interval: 5 * time.Second}
	d := dashboard{history: h, reports: &ReportLog{}}
	handler := d.routes()
	for _, at := range []time.Time{start, start.Add(5 * time.Second)} {
		h.record(at, &Reading{At: at, Pipelines: map[string]*Pipeline{"idle": {Batch: testBatch(5, 6, 10)}}}, nil)
	}
	for _, opt := range []string{"", "view=summary", "view=process", "timings=0"} {
		fields := dashboardJSON[map[string]json.RawMessage](t, dashboardRequest(handler, http.MethodGet, "/api/state?"+opt))
		if _, present := fields["timings"]; present {
			t.Fatalf("timing data in %q", opt)
		}
	}
	v := dashboardJSON[View](t, dashboardRequest(handler, http.MethodGet, "/api/state?timings=1"))
	if v.Timings == nil || !reflect.DeepEqual(v.Timings.AtMost, []uint64{0, 0}) ||
		v.Summary.Seconds != 5 || v.Summary.Batches != 0 || v.Summary.P95 != nil {
		t.Fatalf("unexpected idle state: %+v", v)
	}
	for opt, want := range map[string]int{
		"timings=always": 400, "view=process&timings=1": 400, "timings=1&pipeline=absent": 404,
	} {
		if code := dashboardRequest(handler, http.MethodGet, "/api/state?"+opt).Code; code != want {
			t.Errorf("%s returned %d, want %d", opt, code, want)
		}
	}
}

// Match the requests from the Pipelines list and a selected pipeline.
// Keep the original chart and summary benchmarks comparable across builds.
func BenchmarkBatchTimings(b *testing.B) {
	handler := benchmarkDashboard(b).routes()
	for _, query := range []string{"view=summary", "pipeline=github-checks"} {
		for _, extra := range []string{"", "&timings=1"} {
			b.Run(query+extra, func(b *testing.B) {
				path := "/api/state?range=1h&" + query + extra
				first := dashboardRequest(handler, http.MethodGet, path)
				var v View
				if err := json.Unmarshal(first.Body.Bytes(), &v); err != nil || (v.Timings != nil) != (extra != "") {
					b.Fatal("unexpected timing response")
				}
				b.ReportAllocs()
				b.ResetTimer()
				b.ReportMetric(float64(first.Body.Len()), "bodyB/op")
				for i := 0; i < b.N; i++ {
					rec := dashboardRequest(handler, http.MethodGet, path)
					if rec.Code != http.StatusOK || rec.Body.Len() != first.Body.Len() {
						b.Fatal("incomplete response")
					}
				}
			})
		}
	}
}
