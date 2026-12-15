package main

import (
	"net/http"
	"testing"
)

// The same handler benchmark can run against older versions, which
// return full charts regardless of the requested view.
func BenchmarkDashboardViews(b *testing.B) {
	handler := benchmarkDashboard(b).routes()
	for _, q := range []string{"range=5m", "range=15m", "range=1h", "range=1h&pipeline=github-checks"} {
		for _, extra := range []string{"", "&view=summary"} {
			b.Run(q+extra, func(b *testing.B) {
				path := "/api/state?" + q + extra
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
