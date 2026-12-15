package main

import (
	"context"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"reflect"
	"strings"
	"sync"
	"testing"
	"testing/iotest"
	"time"
)

func orderedBlocks() (string, string) {
	start := strings.Index(validScrape, "# TYPE nomarch_")
	return validScrape[start:], "# HELP process_cpu_seconds_total Process CPU\n" + validScrape[:start]
}

func TestScrapeCacheKeepsOnlyUnchangedPipelines(t *testing.T) {
	block, tail := orderedBlocks()
	source := []byte(block + tail)
	var cache scrapeCache
	a, err := cache.decode(source)
	if err != nil {
		t.Fatal(err)
	}
	a.At, a.Version = time.Unix(99, 0), "v1"
	next := strings.NewReplacer("5.25", "6.5", "4096", "8192", "1700000000", "1700000020").Replace(tail)
	b, err := cache.decode([]byte(block + next))
	if err != nil || a == b || b.Pipelines[scrapePipeline] != a.Pipelines[scrapePipeline] ||
		*b.CPU != 6.5 || *b.RSS != 8192 || b.Started != 1700000020 || !b.At.IsZero() || b.Version != "" {
		t.Fatalf("unexpected process or pipeline reuse: %+v, %v", b, err)
	}
	// Reusing the caller's buffer must never change the cached comparison.
	copy(source, strings.Replace(block, "} 30\n", "} 31\n", 1))
	c, err := cache.decode(source)
	if err != nil || c.Pipelines[scrapePipeline].Added != 31 || a.Pipelines[scrapePipeline].Added != 30 {
		t.Fatalf("changed counter or earlier reading corrupted: %+v, %v", c, err)
	}
	plain, err := cache.decode(source[:len(block)])
	if err != nil || plain.CPU != nil || plain.RSS != nil || plain.Started != 0 {
		t.Fatalf("process metrics survived their removal: %+v, %v", plain, err)
	}
	repeated, err := cache.decode(source[:len(block)])
	if err != nil || plain.Pipelines[scrapePipeline] != repeated.Pipelines[scrapePipeline] {
		t.Fatal("no reuse on a platform without process metrics")
	}
}

func TestScrapeCacheAndFullDecoderAgreeOnChangesAndFailures(t *testing.T) {
	block, tail := orderedBlocks()
	good := block + tail
	added := `nomarch_events_added_total{pipeline="orders \"δ\"\\stage\nB"} 99` + "\n"
	tracking := "# TYPE nomarch_tracking_limit_events gauge\n" +
		`nomarch_tracking_limit_events{pipeline="orders \"δ\"\\stage\nB"} 12` + "\n"
	for name, body := range map[string]string{
		"reordered":             validScrape,
		"new setting":           block + tracking + tail,
		"setting after process": good + tracking,
		"duplicate":             good + added,
		"collision":             good + "# TYPE nomarch_processing gauge\nnomarch_processing 0\n",
		"extra declaration":     good + "# HELP nomarch_extra test\n",
		"unknown process gauge": good + "# TYPE process_other gauge\nprocess_other 2\n",
		"bad type":              good + "# TYPE process_wrong wrong\n",
		"bad syntax":            good + "process_unused{ 1\n",
		"unknown metric":        good + "another 1\n",
		"bad bucket":            strings.Replace(good, "} 18\n", "} 18.5\n", 1),
		"changed count":         strings.Replace(good, "} 12\n", "} 13\n", 1),
		"end of input":          good[:len(good)-1],
		"alternate syntax":      good + `{"nomarch_batch_processing_seconds_count",pipeline="x"} 1.5` + "\n",
		"empty":                 "",
	} {
		t.Run(name, func(t *testing.T) {
			var cache scrapeCache
			for _, text := range []string{good, body, body, good} {
				got, err := cache.decode([]byte(text))
				want, ref := decodeMetrics([]byte(text))
				if !reflect.DeepEqual(got, want) || fmt.Sprint(err) != fmt.Sprint(ref) {
					t.Fatalf("cached = %+v %v, full = %+v %v", got, err, want, ref)
				}
			}
		})
	}
}

func TestLiveReadsEveryHealthAndProcessSample(t *testing.T) {
	block, tail := orderedBlocks()
	var health, scrapes int
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/" {
			health++
			fmt.Fprintf(w, `{"status":"pass","version":"v%d","service_id":"nomarch"}`, health)
		} else {
			scrapes++
			fmt.Fprint(w, block, strings.Replace(tail, "5.25", fmt.Sprint(scrapes), 1))
		}
	}))
	t.Cleanup(server.Close)
	source, err := NewLive(server.URL, 2*time.Second)
	if err != nil {
		t.Fatal(err)
	}
	var first *Pipeline
	for i := 1; i <= 4; i++ {
		at := time.Unix(1700000000+int64(i), 0)
		value, err := source.Read(context.Background(), at)
		if err != nil || !value.At.Equal(at) || value.Version != fmt.Sprintf("v%d", i) || *value.CPU != float64(i) {
			t.Fatalf("sample %d = %+v, %v", i, value, err)
		}
		if i == 1 {
			first = value.Pipelines[scrapePipeline]
		} else if first != value.Pipelines[scrapePipeline] {
			t.Fatal("live samples did not reuse an identical pipeline block")
		}
	}
}

func TestScrapeCacheConcurrentSamples(t *testing.T) {
	block, tail := orderedBlocks()
	var cache scrapeCache
	var wg sync.WaitGroup
	for i := 0; i < 10; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			body := []byte(strings.Replace(block, "} 30\n", fmt.Sprintf("} %d\n", i), 1) + tail)
			for j := 0; j < 10; j++ {
				got, err := cache.decode(body)
				if err != nil || got.Pipelines[scrapePipeline].Added != uint64(i) {
					t.Errorf("sample %d = %+v, %v", i, got, err)
					return
				}
			}
		}()
	}
	wg.Wait()
}

type responseBody func(*http.Request) io.Reader

func (body responseBody) RoundTrip(r *http.Request) (*http.Response, error) {
	return &http.Response{StatusCode: http.StatusOK, Body: io.NopCloser(body(r)), Request: r}, nil
}

func TestLiveResponseLimitsAndRecovery(t *testing.T) {
	const health = `{"service_id":"nomarch","status":"pass","version":"v1"}`
	block, tail := orderedBlocks()
	source, err := NewLive("http://127.0.0.1:1", 10*time.Second)
	if err != nil {
		t.Fatal(err)
	}
	ctx := context.Background()
	padded := func(text string, n int) io.Reader {
		return io.MultiReader(strings.NewReader(text), strings.NewReader(strings.Repeat(" ", n-len(text))))
	}
	var healthSize, metricsSize int
	var interrupted bool
	source.client.Transport = responseBody(func(r *http.Request) io.Reader {
		if r.URL.Path == "/" {
			return padded(health, healthSize)
		}
		if interrupted {
			return io.MultiReader(strings.NewReader(block+tail), iotest.ErrReader(io.ErrUnexpectedEOF))
		}
		if metricsSize == 0 {
			return iotest.OneByteReader(strings.NewReader(block + tail))
		}
		return padded(block+tail, metricsSize)
	})
	for _, tc := range []struct {
		name            string
		health, metrics int
		broken          bool
		failedPath      string
	}{
		{"maximum health", 64 << 10, 0, false, ""},
		{"oversized health", (64 << 10) + 1, 0, false, "/"},
		{"maximum metrics", len(health), 8 << 20, false, ""},
		{"oversized metrics", len(health), (8 << 20) + 1, false, "/metrics"},
		{"read interrupted", len(health), 0, true, "/metrics"},
		{"recovered", len(health), 0, false, ""},
	} {
		t.Run(tc.name, func(t *testing.T) {
			healthSize, metricsSize, interrupted = tc.health, tc.metrics, tc.broken
			got, err := source.Read(ctx, time.Unix(10, 0))
			if tc.failedPath != "" {
				if got != nil || err == nil || err.Error() != "invalid or oversized response from "+tc.failedPath {
					t.Fatalf("got %+v, %v", got, err)
				}
			} else if err != nil || got.Version != "v1" || got.Pipelines[scrapePipeline].Added != 30 {
				t.Fatalf("got %+v, %v", got, err)
			}
			if (source.spare.Load() == nil) != (metricsSize > maxReusableBytes) {
				t.Fatal("kept an oversized response or lost a reusable buffer")
			}
		})
	}
	if source.metrics.block == nil || cap(source.metrics.block) > maxReusableBytes {
		t.Fatal("wrong cached prefix after recovery")
	}
}

func TestCacheDropsOversizedPrefix(t *testing.T) {
	block, tail := orderedBlocks()
	var cache scrapeCache
	for _, size := range []int{maxReusableBytes, maxReusableBytes + 1} {
		help := "# HELP nomarch_spare "
		body := help + strings.Repeat("a", size-len(help)-1-len(block)) + "\n" + block + tail
		r, err := cache.decode([]byte(body))
		if err != nil || r.Pipelines[scrapePipeline].Added != 30 || len(cache.block) > maxReusableBytes ||
			(cache.block == nil) != (size > maxReusableBytes) {
			t.Fatalf("prefix size %d, cached %d, error %v", size, len(cache.block), err)
		}
	}
}

func TestLiveConcurrentReadsKeepBuffersSeparate(t *testing.T) {
	type index struct{}
	block, tail := orderedBlocks()
	s, err := NewLive("http://127.0.0.1:1", 5*time.Second)
	if err != nil {
		t.Fatal(err)
	}
	s.client.Transport = responseBody(func(r *http.Request) io.Reader {
		i := r.Context().Value(index{}).(int)
		if r.URL.Path == "/" {
			return strings.NewReader(fmt.Sprintf(`{"status":"pass","service_id":"nomarch","version":"v%d"}`, i))
		}
		return strings.NewReader(strings.Replace(block, "} 30\n", fmt.Sprintf("} %d\n", i), 1) + tail)
	})
	var group sync.WaitGroup
	for i := 0; i < 16; i++ {
		group.Add(1)
		go func() {
			defer group.Done()
			ctx := context.WithValue(context.Background(), index{}, i)
			for j := 0; j < 10; j++ {
				at := time.Unix(int64(i), int64(j))
				got, err := s.Read(ctx, at)
				if err != nil || got.At != at || got.Version != fmt.Sprintf("v%d", i) || got.Pipelines[scrapePipeline].Added != uint64(i) {
					t.Errorf("read %d/%d: %+v, %v", i, j, got, err)
					return
				}
			}
		}()
	}
	group.Wait()
}
