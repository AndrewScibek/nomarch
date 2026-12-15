package main

import (
	"bytes"
	"context"
	"fmt"
	"io"
	"net/http"
	"strings"
	"testing"
	"time"
)

// Include the health request, the response size limits and the complete
// decoder. Fixed in-memory HTTP responses leave out the network and server.
type scrapeTransport struct {
	frames [][]byte
	index  int
}

func (s *scrapeTransport) RoundTrip(r *http.Request) (*http.Response, error) {
	var body io.Reader
	switch r.URL.Path {
	case "/":
		body = strings.NewReader(`{"status":"pass","version":"v1","service_id":"nomarch"}`)
	case "/metrics":
		body = bytes.NewReader(s.frames[s.index%len(s.frames)])
		s.index++
	default:
		return nil, fmt.Errorf("unexpected path %s", r.URL.Path)
	}
	return &http.Response{StatusCode: 200, Body: io.NopCloser(body), Request: r}, nil
}

// Reuse the server's fourteen bucket bounds including +Inf. Put the
// changing pipeline count late in the block to exercise the prefix check.
func benchmarkScrape(size, generation, cpu int) []byte {
	var out strings.Builder
	declare := func(name, kind string) {
		fmt.Fprintf(&out, "# HELP %s Test value.\n# TYPE %s %s\n", name, name, kind)
	}
	const hist = "nomarch_batch_processing_seconds"
	declare(hist, "histogram")
	for p := 0; p < size; p++ {
		for i, bound := range strings.Fields("0.000001 0.000005 0.00001 0.00005 0.0001 0.0005 0.001 0.005 0.01 0.05 0.1 0.5 1 +Inf") {
			fmt.Fprintf(&out, "%s_bucket{pipeline=\"tenant-%03d\",le=\"%s\"} %d\n", hist, p, bound, 10*(i+1))
		}
		fmt.Fprintf(&out, "%s_sum{pipeline=\"tenant-%03d\"} 0.05\n%s_count{pipeline=\"tenant-%03d\"} 140\n", hist, p, hist, p)
	}
	for _, name := range metricNames {
		if name == hist {
			continue
		}
		kind := "gauge"
		if strings.HasSuffix(name, "_total") {
			kind = "counter"
		}
		declare(name, kind)
		for p := 0; p < size; p++ {
			v := 100
			switch name {
			case "nomarch_completion_logging_enabled", "nomarch_metadata_logging_enabled":
				v = 1
			case "nomarch_tracking_limit_events":
				v = 10000
			case "nomarch_tracked_events":
				if p == size-1 {
					v += generation
				}
			}
			fmt.Fprintf(&out, "%s{pipeline=\"tenant-%03d\"} %d\n", name, p, v)
		}
	}
	for _, item := range []struct {
		name  string
		value int
	}{
		{"process_cpu_seconds_total", 100 + cpu}, {"process_max_fds", 1048576},
		{"process_open_fds", 32}, {"process_resident_memory_bytes", 8388608},
		{"process_start_time_seconds", 1700000000}, {"process_threads", 8},
		{"process_virtual_memory_bytes", 134217728},
	} {
		kind := "gauge"
		if strings.HasSuffix(item.name, "_total") {
			kind = "counter"
		}
		declare(item.name, kind)
		fmt.Fprintf(&out, "%s %d\n", item.name, item.value)
	}
	return []byte(out.String())
}

func BenchmarkCollectorRead(b *testing.B) {
	for _, size := range []int{2, 32, 128} {
		for _, load := range []struct {
			name   string
			period int
		}{
			{"idle", 0}, {"occasional", 5}, {"changing", 1},
		} {
			b.Run(fmt.Sprintf("%d/%s", size, load.name), func(b *testing.B) {
				source, err := NewLive("http://127.0.0.1:1", time.Second)
				if err != nil {
					b.Fatal(err)
				}
				fixture := new(scrapeTransport)
				source.client.Transport = fixture
				for i := 0; i < 10; i++ {
					generation := 0
					if load.period > 0 {
						generation = (i / load.period) % 2
					}
					fixture.frames = append(fixture.frames, benchmarkScrape(size, generation, i))
				}
				now, ctx := time.Unix(1700000100, 0), context.Background()
				last := fmt.Sprintf("tenant-%03d", size-1)
				// Warm the decoder to the last frame before the sequence repeats.
				fixture.index = 9
				if _, err = source.Read(ctx, now); err != nil {
					b.Fatal(err)
				}
				b.ReportAllocs()
				b.ResetTimer()
				for i := 0; i < b.N; i++ {
					r, err := source.Read(ctx, now)
					want := 100
					if load.period > 0 {
						want += (i / load.period) % 2
					}
					if err != nil || len(r.Pipelines) != size || r.Pipelines[last].Tracked != uint64(want) || *r.CPU != float64(100+i%10) {
						b.Fatalf("wrong read at %d: %v", i, err)
					}
				}
				b.StopTimer()
				b.ReportMetric(float64(len(fixture.frames[0])), "scrape-B")
			})
		}
	}
}
