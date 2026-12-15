package main

import (
	"net/http"
	"testing"
)

// Replay a warm Loss reports tab. A missing version means the server
// requires a fresh response. Keep the same benchmark runnable on older
// builds. JSON bytes exclude headers and the test recorder's copies.
func BenchmarkReportRefresh(b *testing.B) {
	for _, tc := range []struct {
		name        string
		size, every int
	}{
		{"empty", 0, 0},
		{"one", 1, 0},
		{"quiet", maxReports, 0},
		{"one-in-twelve", maxReports, 12},
		{"busy", maxReports, 1},
	} {
		b.Run(tc.name, func(b *testing.B) {
			d := benchmarkDashboard(b)
			d.reports = &ReportLog{}
			d.reports.status("", false)
			log := d.reports
			makeRow := func(i int) Report {
				return Report{At: 1700000000000, Pipeline: "tenant-onboarding",
					ID: reportID(i), Missing: []string{"owner-access"}, Mask: "0b00000000000000000000000000000011"}
			}
			for i := 0; i < tc.size; i++ {
				log.add([]Report{makeRow(i)})
			}
			h := d.routes()
			const header = "Nomarch-Report-Version"
			get := func(path string) (string, int) {
				r := dashboardRequest(h, http.MethodGet, path)
				if r.Code != http.StatusOK {
					b.Fatalf("GET %s returned %d", path, r.Code)
				}
				return r.Header().Get(header), r.Body.Len()
			}
			version, size := get("/api/reports")
			var bodies, loads int64
			b.ReportAllocs()
			b.ResetTimer()
			for i := 0; i < b.N; i++ {
				if tc.every > 0 && i%tc.every == 0 {
					log.add([]Report{makeRow(i + tc.size)})
				}
				next, n := get("/api/state?range=15m&view=summary")
				bodies += int64(n)
				if next == "" || next != version {
					var got int
					version, got = get("/api/reports")
					if got != size {
						b.Fatal("unexpected change in report size")
					}
					loads++
					bodies += int64(got)
				}
			}
			b.StopTimer()
			b.ReportMetric(float64(bodies)/float64(b.N), "bodyB/op")
			b.ReportMetric(float64(loads)/float64(b.N), "lists/op")
		})
	}
}
