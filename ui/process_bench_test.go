package main

import (
	"encoding/json"
	"net/http"
	"testing"
)

// Measure the three responses over the same hour of demo readings. Make
// a fresh request and response recorder per call, like BenchmarkDashboardViews.
func BenchmarkConnection(b *testing.B) {
	handler := benchmarkDashboard(b).routes()
	for _, mode := range []string{"summary", "process", "full"} {
		for _, span := range []string{"5m", "15m", "1h"} {
			b.Run(mode+"/"+span, func(b *testing.B) {
				path := "/api/state?range=" + span + "&view=" + mode
				first := dashboardRequest(handler, http.MethodGet, path)
				var v View
				if err := json.Unmarshal(first.Body.Bytes(), &v); err != nil {
					b.Fatal(err)
				}
				if len(v.Pipelines) != 8 || v.Summary.Seconds != float64(v.Range)/1000 {
					b.Fatal("unexpected history")
				}
				switch mode {
				case "process":
					if len(v.ProcessBars) < 30 || len(v.ProcessBars) > 31 || len(v.Points) > 0 {
						b.Fatal("incomplete process response")
					}
				case "full":
					if int64(len(v.Points)) != v.Range/v.Interval || len(v.ProcessBars) > 0 {
						b.Fatal("incomplete chart response")
					}
				case "summary":
					if len(v.Points)+len(v.ProcessBars) > 0 {
						b.Fatal("unexpected charts in summary")
					}
				}
				size := first.Body.Len()
				b.ReportAllocs()
				b.ResetTimer()
				b.ReportMetric(float64(size), "bodyB/op")
				for i := 0; i < b.N; i++ {
					out := dashboardRequest(handler, http.MethodGet, path)
					if out.Code != http.StatusOK || out.Body.Len() != size {
						b.Fatal("inconsistent response")
					}
				}
			})
		}
	}
}
