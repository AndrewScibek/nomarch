package main

import (
	"net/http"
	"testing"
	"time"
)

// Use the same hour of generated history for each trial. Exclude the
// cost of populating the collector and validate the amount of work.
func benchmarkDashboard(b *testing.B) *dashboard {
	b.Helper()
	d := &dashboard{demo: true, history: &History{interval: 5 * time.Second}, reports: &ReportLog{}}
	d.config = newDemo(time.Unix(1700000000, 0), d.history, d.reports).config
	return d
}

func BenchmarkHistory(b *testing.B) {
	d := benchmarkDashboard(b)
	for _, tc := range []struct {
		window   time.Duration
		pipeline string
	}{
		{5 * time.Minute, ""},
		{15 * time.Minute, ""},
		{time.Hour, ""},
		{time.Hour, "github-checks"},
	} {
		b.Run(tc.window.String()+"/"+tc.pipeline, func(b *testing.B) {
			b.ReportAllocs()
			for i := 0; i < b.N; i++ {
				v := d.history.view(tc.window, tc.pipeline, d.config)
				if len(v.Points) != int(tc.window/d.history.interval) || len(v.Pipelines) != 8 || v.Selected != tc.pipeline || v.Summary.Batches == 0 {
					b.Fatal("incomplete history")
				}
			}
		})
	}
}

func BenchmarkDashboardState(b *testing.B) {
	handler := benchmarkDashboard(b).routes()
	for _, q := range []string{"range=5m", "range=15m", "range=1h", "range=1h&pipeline=github-checks"} {
		b.Run(q, func(b *testing.B) {
			path := "/api/state?" + q
			expected := dashboardRequest(handler, http.MethodGet, path).Body.Len()
			b.ReportAllocs()
			b.ResetTimer()
			for i := 0; i < b.N; i++ {
				rec := dashboardRequest(handler, http.MethodGet, path)
				if rec.Code != http.StatusOK || rec.Body.Len() != expected {
					b.Fatal("incomplete response")
				}
			}
		})
	}
}
