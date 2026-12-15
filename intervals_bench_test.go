package main

import (
	"errors"
	"net/http"
	"testing"
	"time"
)

// Isolate the collector's work after parsing. Each iteration records
// 722 already parsed samples, including the baseline and retention margin.
func BenchmarkHistoryRecord(b *testing.B) {
	source := benchmarkDashboard(b).history
	n := len(source.entries)
	if n != 722 {
		b.Fatalf("expected 722 readings, got %d", n)
	}
	b.ReportAllocs()
	b.ResetTimer()
	b.ReportMetric(float64(n), "samples/op")
	for i := 0; i < b.N; i++ {
		h := History{interval: source.interval}
		for _, s := range source.entries {
			h.record(s.At, s.Reading, nil)
		}
		if len(h.entries) != n || h.problem != "" {
			b.Fatal("lost a reading")
		}
	}
}

// Keep the eight-pipeline demo and HTTP handler. Inject one failed
// collection, one individual counter reset, or refusals on every pipeline.
func BenchmarkDashboardInterruptions(b *testing.B) {
	for _, scenario := range []string{"scrape", "reset", "refusals"} {
		d := benchmarkDashboard(b)
		original := d.history
		h := &History{interval: original.interval}
		for i, s := range original.entries {
			value := *s.Reading
			middle := i == len(original.entries)/2
			if scenario == "scrape" && middle {
				h.record(value.At.Add(-time.Second), nil, errors.New("interrupted"))
			}
			if scenario == "refusals" || (scenario == "reset" && middle) {
				value.Pipelines = make(map[string]*Pipeline, len(s.Pipelines))
				for name, p := range s.Pipelines {
					row := *p
					if scenario == "refusals" {
						row.LimitRejected += uint64(i)
					} else if name == "github-checks" {
						row.Added = 0
					}
					value.Pipelines[name] = &row
				}
			}
			h.record(value.At, &value, nil)
		}
		d.history = h
		view := h.view(time.Hour, "", d.config, true)
		if len(view.Points) != 720 || (scenario == "refusals" && (view.Summary.LimitRejected != 720*8 || view.Gaps != 0)) ||
			(scenario != "refusals" && view.Gaps != 1) {
			b.Fatalf("invalid %s history", scenario)
		}
		handler := d.routes()
		for _, extra := range []string{"", "&view=summary"} {
			b.Run(scenario+extra, func(b *testing.B) {
				path := "/api/state?range=1h" + extra
				expected := dashboardRequest(handler, http.MethodGet, path).Body.Len()
				b.ReportAllocs()
				b.ResetTimer()
				b.ReportMetric(float64(expected), "bodyB/op")
				for i := 0; i < b.N; i++ {
					rec := dashboardRequest(handler, http.MethodGet, path)
					if rec.Code != http.StatusOK || rec.Body.Len() != expected {
						b.Fatal("incomplete response")
					}
				}
			})
		}
	}
}
