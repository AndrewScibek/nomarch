package main

import (
	"context"
	"fmt"
	"net/http"
	"net/http/httptest"
	"reflect"
	"strings"
	"testing"
	"time"
)

const scrapePipeline = "orders \"δ\"\\stage\nB"

const validScrape = `# TYPE process_cpu_seconds_total counter
process_cpu_seconds_total 5.25
# TYPE process_resident_memory_bytes gauge
process_resident_memory_bytes 4096
# TYPE process_start_time_seconds gauge
process_start_time_seconds 1700000000
# TYPE nomarch_events_added_total counter
nomarch_events_added_total{pipeline="orders \"δ\"\\stage\nB"} 30
# TYPE nomarch_events_updated_total counter
nomarch_events_updated_total{pipeline="orders \"δ\"\\stage\nB"} 20
# TYPE nomarch_events_completed_total counter
nomarch_events_completed_total{pipeline="orders \"δ\"\\stage\nB"} 12
# TYPE nomarch_events_expired_total counter
nomarch_events_expired_total{pipeline="orders \"δ\"\\stage\nB"} 10
# TYPE nomarch_events_incomplete_total counter
nomarch_events_incomplete_total{pipeline="orders \"δ\"\\stage\nB"} 2
# TYPE nomarch_events_suppressed_total counter
nomarch_events_suppressed_total{pipeline="orders \"δ\"\\stage\nB"} 1
# TYPE nomarch_queue_full_total counter
nomarch_queue_full_total{pipeline="orders \"δ\"\\stage\nB"} 3
# TYPE nomarch_limit_rejected_total counter
nomarch_limit_rejected_total{pipeline="orders \"δ\"\\stage\nB"} 4
# TYPE nomarch_unavailable_total counter
nomarch_unavailable_total{pipeline="orders \"δ\"\\stage\nB"} 0
# TYPE nomarch_tracked_events gauge
nomarch_tracked_events{pipeline="orders \"δ\"\\stage\nB"} 16
# TYPE nomarch_queued_batches gauge
nomarch_queued_batches{pipeline="orders \"δ\"\\stage\nB"} 5
# TYPE nomarch_batch_processing_seconds histogram
nomarch_batch_processing_seconds_bucket{le="0.001",pipeline="orders \"δ\"\\stage\nB"} 12
nomarch_batch_processing_seconds_bucket{pipeline="orders \"δ\"\\stage\nB",le="0.005"} 18
nomarch_batch_processing_seconds_bucket{pipeline="orders \"δ\"\\stage\nB",le="+Inf"} 20
nomarch_batch_processing_seconds_sum{pipeline="orders \"δ\"\\stage\nB"} 0.042
nomarch_batch_processing_seconds_count{pipeline="orders \"δ\"\\stage\nB"} 20
`

func TestLiveReadsNomarchHealthAndMetrics(t *testing.T) {
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet {
			t.Errorf("upstream method = %s, want GET", r.Method)
		}
		switch r.URL.Path {
		case "/proxy/":
			w.Header().Set("Content-Type", "application/json")
			fmt.Fprint(w, `{"status":"pass","version":"v0.1.0","service_id":"nomarch"}`)
		case "/proxy/metrics":
			if got := r.Header.Get("Accept"); got != "text/plain; version=0.0.4" {
				t.Errorf("metrics Accept = %q", got)
			}
			w.Header().Set("Content-Type", "text/plain; version=0.0.4")
			fmt.Fprint(w, validScrape)
		default:
			t.Errorf("unexpected upstream path %q", r.URL.Path)
			http.NotFound(w, r)
		}
	}))
	t.Cleanup(upstream.Close)
	source, err := NewLive(upstream.URL+"/proxy/", 3*time.Second)
	if err != nil {
		t.Fatal(err)
	}
	at := time.Unix(1700000010, 3)
	got, err := source.Read(context.Background(), at)
	if err != nil {
		t.Fatal(err)
	}
	if !got.At.Equal(at) || got.Version != "v0.1.0" || got.Started != 1700000000 ||
		got.CPU == nil || *got.CPU != 5.25 || got.RSS == nil || *got.RSS != 4096 {
		t.Errorf("wrong reading metadata or process metrics: %+v", got)
	}
	want := Pipeline{
		Counters: Counters{
			Added: 30, Updated: 20, Completed: 12, Expired: 10, Incomplete: 2,
			Suppressed: 1, QueueFull: 3, LimitRejected: 4,
		},
		Tracked: 16, Queued: 5,
		Batch: Histogram{Bounds: []float64{.001, .005}, Cumulative: []uint64{12, 18}, Count: 20},
	}
	if len(got.Pipelines) != 1 || !reflect.DeepEqual(got.Pipelines[scrapePipeline], &want) {
		t.Errorf("scraped pipelines = %+v, escaped pipeline = %+v; want %+v",
			got.Pipelines, got.Pipelines[scrapePipeline], want)
	}
}

func TestLiveDoesNotFollowUpstreamRedirect(t *testing.T) {
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/" {
			t.Errorf("unexpected upstream path %q", r.URL.Path)
			http.NotFound(w, r)
			return
		}
		http.Redirect(w, r, "/elsewhere", http.StatusFound)
	}))
	t.Cleanup(upstream.Close)
	source, err := NewLive(upstream.URL, 3*time.Second)
	if err != nil {
		t.Fatal(err)
	}
	if got, err := source.Read(context.Background(), time.Unix(1700000010, 0)); got != nil ||
		err == nil || !strings.Contains(err.Error(), "HTTP 302") {
		t.Fatalf("Read() = %v, %v; want HTTP 302 and no reading", got, err)
	}
}

func TestDecodeMetricsRejectsIncompleteOrMalformedScrapes(t *testing.T) {
	const counter = `nomarch_events_incomplete_total{pipeline="orders \"δ\"\\stage\nB"} 2` + "\n"
	const finiteBucket = `nomarch_batch_processing_seconds_bucket{le="0.001",pipeline="orders \"δ\"\\stage\nB"} 12`
	const finalBucket = `nomarch_batch_processing_seconds_bucket{pipeline="orders \"δ\"\\stage\nB",le="+Inf"} 20`
	cases := []struct {
		name string
		body string
		want string
	}{
		{"missing counter", strings.Replace(validScrape, counter, "", 1), "incomplete"},
		{"duplicate counter", strings.Replace(validScrape, counter, counter+counter, 1), "duplicate"},
		{"fractional counter", strings.Replace(validScrape, counter, strings.Replace(counter, " 2", " 2.5", 1), 1), "invalid pipeline"},
		{"bad label escape", strings.Replace(validScrape, `\nB`, `\zB`, 1), "could not parse"},
		{"noncumulative buckets", strings.Replace(validScrape, finiteBucket, strings.Replace(finiteBucket, " 12", " 19", 1), 1), "invalid processing histogram"},
		{"inconsistent count", strings.Replace(validScrape, finalBucket, strings.Replace(finalBucket, " 20", " 19", 1), 1), "invalid final"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			got, err := decodeMetrics([]byte(tc.body))
			if got != nil || err == nil || !strings.Contains(err.Error(), tc.want) {
				t.Errorf("decodeMetrics() = %v, %v; want error containing %q", got, err, tc.want)
			}
		})
	}
}

func TestDecodeMetricsRejectsMalformedHistogramCounts(t *testing.T) {
	const firstBucket = `nomarch_batch_processing_seconds_bucket{le="0.001",pipeline="orders \"δ\"\\stage\nB"}`
	const secondBucket = `nomarch_batch_processing_seconds_bucket{pipeline="orders \"δ\"\\stage\nB",le="0.005"}`
	const finalBucket = `nomarch_batch_processing_seconds_bucket{pipeline="orders \"δ\"\\stage\nB",le="+Inf"}`
	const count = `nomarch_batch_processing_seconds_count{pipeline="orders \"δ\"\\stage\nB"}`

	zeroBuckets := strings.NewReplacer(
		firstBucket+" 12", firstBucket+" 0",
		secondBucket+" 18", secondBucket+" 0",
		finalBucket+" 20", finalBucket+" 0",
		count+" 20\n", "",
	).Replace(validScrape)
	cases := map[string]string{
		"missing zero count":       zeroBuckets,
		"fractional finite bucket": strings.Replace(validScrape, firstBucket+" 12", firstBucket+" 12.5", 1),
		"fractional final bucket":  strings.Replace(validScrape, finalBucket+" 20", finalBucket+" 20.5", 1),
		"duplicate final bucket":   strings.Replace(validScrape, finalBucket+" 20\n", strings.Repeat(finalBucket+" 20\n", 2), 1),
		"missing final bucket":     strings.Replace(validScrape, finalBucket+" 20\n", "", 1),
	}
	for name, value := range map[string]string{
		"negative count":     "-1",
		"fractional count":   "20.5",
		"NaN count":          "NaN",
		"infinite count":     "+Inf",
		"negative infinity":  "-Inf",
		"out of range count": "18446744073709551616",
	} {
		// Keep _count and +Inf equal so their disagreement cannot cause the rejection.
		cases[name] = strings.NewReplacer(
			count+" 20", count+" "+value,
			finalBucket+" 20", finalBucket+" "+value,
		).Replace(validScrape)
	}
	for name, body := range cases {
		t.Run(name, func(t *testing.T) {
			if got, err := decodeMetrics([]byte(body)); got != nil || err == nil {
				t.Errorf("decodeMetrics() = %v, %v; want rejection", got, err)
			}
		})
	}
}

func TestHistogramNameMatching(t *testing.T) {
	quoted := strings.Replace(validScrape, "nomarch_batch_processing_seconds_count{", "{\"nomarch_batch_processing_seconds_count\",", 1)
	if _, err := decodeMetrics([]byte(quoted)); err == nil {
		t.Fatal("unexpected quoted-name syntax accepted")
	}
	if _, err := decodeMetrics([]byte(validScrape + "nomarch_batch_processing_seconds_count_extra 0.5\n")); err != nil {
		t.Fatalf("unrelated metric rejected: %v", err)
	}
}
