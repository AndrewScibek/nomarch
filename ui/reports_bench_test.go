package main

import (
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// Measure a single read from an open file. Reuse the same file on every
// iteration, starting with an empty report list and an offset of zero.
func BenchmarkReportRead(b *testing.B) {
	for _, tc := range []struct {
		name         string
		lines, every int
	}{
		{"one-loss", 1, 1},
		{"small", 200, 10},
		{"completions", 10000, 0},
		{"sparse", 10000, 100},
		{"mixed", 10000, 10},
		{"losses", 10000, 1},
	} {
		b.Run(tc.name, func(b *testing.B) {
			var text strings.Builder
			losses := 0
			last := ""
			for i := 1; i <= tc.lines; i++ {
				id := reportID(i)
				fmt.Fprintf(&text, "[%s INFO  nomarch::processor] event id %s ", reportTimestamp, id)
				if tc.every != 0 && i%tc.every == 0 {
					losses++
					last = id
					fmt.Fprintf(&text, "did not complete pipeline \"tenant-onboarding\" : 0b%032b missing [\"owner-access\"]\n", 3+8*(losses%2))
				} else {
					fmt.Fprintf(&text, "completed pipeline \"tenant-onboarding\" : 0b%032b\n", 15)
				}
			}
			size := int64(text.Len())
			if size > readLimit {
				b.Fatal("fixture exceeds one read")
			}
			path := filepath.Join(b.TempDir(), "reports.log")
			if err := os.WriteFile(path, []byte(text.String()), 0o600); err != nil {
				b.Fatal(err)
			}
			file, err := os.Open(path)
			if err != nil {
				b.Fatal(err)
			}
			b.Cleanup(func() { file.Close() })
			b.SetBytes(size)
			b.ReportAllocs()
			b.ResetTimer()
			for i := 0; i < b.N; i++ {
				log := ReportLog{file: file}
				log.readTo(size)
				if log.offset != size || log.info.Problem != "" || log.info.Partial != (losses > maxReports) ||
					len(log.list) != min(losses, maxReports) || (losses > 0 && log.list[len(log.list)-1].ID != last) {
					b.Fatal("wrong retained reports")
				}
			}
		})
	}
}

// Once the list fills, most polls append a small number of newer losses.
// Isolate retention from decoding, file I/O and concurrent API readers.
func BenchmarkReportRetention(b *testing.B) {
	for _, count := range []int{1, 20, maxReports} {
		b.Run(fmt.Sprintf("%d", count), func(b *testing.B) {
			log := ReportLog{list: make([]Report, maxReports)}
			reports := make([]Report, count)
			for i := range reports {
				reports[i].ID = reportID(i)
			}
			b.ReportAllocs()
			b.ResetTimer()
			for i := 0; i < b.N; i++ {
				log.add(reports)
			}
			b.StopTimer()
			if !log.info.Partial || log.info.Count != maxReports || log.list[maxReports-1].ID != reportID(count-1) {
				b.Fatal("incorrect retained reports")
			}
		})
	}
}
