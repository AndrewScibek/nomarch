package main

import (
	"net/http"
	"net/http/httptest"
	"testing"
)

// Replay a warm Loss reports tab. A missing version means the server
// requires a fresh response. Keep the same benchmark runnable on older
// builds. JSON bytes exclude headers and the test recorder's copies.
func BenchmarkReportRefresh(b *testing.B) {
	for _, tc := range []struct {
		name               string
		size, every, added int
	}{
		{"empty", 0, 0, 0},
		{"one", 1, 0, 0},
		{"quiet", maxReports, 0, 0},
		{"one-in-twelve", maxReports, 12, 1},
		{"busy", maxReports, 1, 1},
		{"replace", maxReports, 1, maxReports},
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
			// Alternate decoded inputs. Exclude formatting, log I/O and parsing.
			var updates [2][]Report
			for i := range updates {
				for j := 0; j < tc.added; j++ {
					updates[i] = append(updates[i], makeRow(tc.size+i*tc.added+j))
				}
			}
			h := d.routes()
			const header = "Nomarch-Report-Version"
			get := func(path string, after string) (string, int) {
				request := httptest.NewRequest(http.MethodGet, "http://localhost"+path, nil)
				if after != "" {
					request.Header.Set("Nomarch-Report-After", after)
				}
				r := httptest.NewRecorder()
				h.ServeHTTP(r, request)
				if r.Code != http.StatusOK {
					b.Fatalf("GET %s returned %d", path, r.Code)
				}
				return r.Header().Get(header), r.Body.Len()
			}
			version, size := get("/api/reports", "")
			var bodies, loads int64
			b.ReportAllocs()
			b.ResetTimer()
			for i := 0; i < b.N; i++ {
				if tc.every > 0 && i%tc.every == 0 {
					log.add(updates[i/tc.every%2])
				}
				next, n := get("/api/state?range=15m&view=summary", "")
				bodies += int64(n)
				if next == "" || next != version {
					var got int
					version, got = get("/api/reports", version)
					if got == 0 || got > size || (tc.added == maxReports && got != size) {
						b.Fatal("unexpected change in report size")
					}
					loads++
					bodies += int64(got)
				}
			}
			b.StopTimer()
			if version != "" && ((tc.every == 0 && loads != 0) || (tc.every != 0 && loads != int64((b.N+tc.every-1)/tc.every))) {
				b.Fatal("unexpected number of report requests")
			}
			b.ReportMetric(float64(bodies)/float64(b.N), "bodyB/op")
			b.ReportMetric(float64(loads)/float64(b.N), "lists/op")
		})
	}
}
