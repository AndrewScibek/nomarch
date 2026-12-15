package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"net/http"
	"net/url"
	"slices"
	"strconv"
	"strings"
	"sync/atomic"
	"time"
	"unicode"

	dto "github.com/prometheus/client_model/go"
	"github.com/prometheus/common/expfmt"
	"github.com/prometheus/common/model"
)

// These names and units match Nomarch's Prometheus endpoint. Counters are
// cumulative at the source. Only differences between valid scrapes are shown
// in the dashboard's time range.
type Counters struct {
	Added         uint64 `json:"added"`
	Updated       uint64 `json:"updated"`
	Completed     uint64 `json:"completed"`
	Expired       uint64 `json:"expired"`
	Incomplete    uint64 `json:"incomplete"`
	Suppressed    uint64 `json:"suppressed"`
	QueueFull     uint64 `json:"queueFull"`
	LimitRejected uint64 `json:"limitRejected"`
	Unavailable   uint64 `json:"unavailable"`
}

type Histogram struct {
	Bounds     []float64
	Cumulative []uint64
	Count      uint64
}

// Older servers omit these gauges. Keep a missing setting distinct from
// an explicit zero and from the separate configuration file.
type PipelineSettings struct {
	CompletionLogging *bool    `json:"completionLogging,omitempty"`
	MetadataLogging   *bool    `json:"metadataLogging,omitempty"`
	TrackingLimit     *float64 `json:"trackingLimit,omitempty"`
	TrackingWindow    *float64 `json:"trackingWindow,omitempty"`
}

type Pipeline struct {
	PipelineSettings
	Counters
	Tracked uint64
	Queued  uint64
	Batch   Histogram
}

// Pipelines and their histogram slices are immutable once a source returns
// a reading. Several adjacent readings can share the same pipeline values.
type Reading struct {
	At        time.Time
	Version   string
	Started   float64
	CPU       *float64
	RSS       *uint64
	Pipelines map[string]*Pipeline
}

type Source interface {
	Read(context.Context, time.Time) (*Reading, error)
}

type Live struct {
	base    string
	client  *http.Client
	metrics scrapeCache
	spare   atomic.Pointer[bytes.Buffer]
}

// The operator chooses a single upstream at startup. Browser requests cannot
// supply URLs, follow redirects or submit events through the dashboard.
func NewLive(address string, timeout time.Duration) (*Live, error) {
	u, err := url.Parse(address)
	if err != nil || (u.Scheme != "http" && u.Scheme != "https") || u.Hostname() == "" || u.User != nil || u.RawQuery != "" || u.ForceQuery || u.Fragment != "" {
		return nil, errors.New("use an http(s) Nomarch address without credentials, a query or a fragment")
	}
	return &Live{
		base:   strings.TrimRight(u.String(), "/"),
		client: &http.Client{Timeout: timeout, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }},
	}, nil
}

// The response is valid until the next call using the same buffer.
func (s *Live) get(ctx context.Context, path string, limit int64, buf *bytes.Buffer) ([]byte, error) {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, s.base+path, nil)
	if err != nil {
		return nil, errors.New("invalid upstream address")
	}
	if path == "/metrics" {
		req.Header.Set("Accept", "text/plain; version=0.0.4")
	}
	res, err := s.client.Do(req)
	if err != nil {
		return nil, fmt.Errorf("could not reach Nomarch at %s", path)
	}
	defer res.Body.Close()
	if res.StatusCode != http.StatusOK {
		return nil, fmt.Errorf("Nomarch returned HTTP %d for %s", res.StatusCode, path)
	}
	buf.Reset()
	n, err := buf.ReadFrom(io.LimitReader(res.Body, limit+1))
	if err != nil || n > limit {
		return nil, fmt.Errorf("invalid or oversized response from %s", path)
	}
	return buf.Bytes(), nil
}

func (s *Live) Read(ctx context.Context, at time.Time) (*Reading, error) {
	// There is one regular collector. Lend its spare buffer to a single
	// read at a time and avoid retaining an unusually large response.
	buf := s.spare.Swap(nil)
	if buf == nil {
		buf = new(bytes.Buffer)
	}
	defer func() {
		if buf.Cap() <= maxReusableBytes {
			s.spare.Store(buf)
		}
	}()
	health, err := s.get(ctx, "/", 64<<10, buf)
	if err != nil {
		return nil, err
	}
	var h struct {
		Status  string `json:"status"`
		Version string `json:"version"`
		Service string `json:"service_id"`
	}
	if json.Unmarshal(health, &h) != nil || h.Service != "nomarch" || h.Status != "pass" {
		return nil, errors.New("the upstream did not return a passing Nomarch health response")
	}
	body, err := s.get(ctx, "/metrics", 8<<20, buf)
	if err != nil {
		return nil, err
	}
	data, err := s.metrics.decode(body)
	if err != nil {
		return nil, err
	}
	data.At = at
	data.Version = h.Version
	return data, nil
}

func scalar(sample *dto.Metric) (float64, bool) {
	var n float64
	switch {
	case sample.Counter != nil:
		n = sample.Counter.GetValue()
	case sample.Gauge != nil:
		n = sample.Gauge.GetValue()
	default:
		return 0, false
	}
	return n, n >= 0 && !math.IsNaN(n) && !math.IsInf(n, 0)
}

func validCount(n float64) bool {
	return n >= 0 && n < 1<<64 && math.Trunc(n) == n
}

// expfmt converts histogram counts to uint64 before returning the family.
// Validate the raw values first so invalid numbers cannot wrap or truncate.
func validateCounts(data []byte) error {
	for len(data) > 0 {
		line, rest, _ := bytes.Cut(data, []byte{'\n'})
		data = rest
		line = bytes.TrimSpace(line)
		// The server negotiates the 0.0.4 text format, where a sample
		// starts with the metric name. Don't let an alternative name
		// encoding bypass validation in a more permissive parser.
		end := bytes.IndexAny(line, "{ \t")
		if end == 0 {
			return errors.New("expected a plain Prometheus metric name")
		}
		if end < 0 {
			continue
		}
		switch string(line[:end]) {
		case "nomarch_batch_processing_seconds_bucket", "nomarch_batch_processing_seconds_count":
		default:
			continue
		}
		// Only the first field holds the count. A timestamp can follow it.
		value := bytes.TrimSpace(line[bytes.LastIndexByte(line, '}')+1:])
		if len(value) == 0 {
			return errors.New("missing processing histogram count")
		}
		if stop := bytes.IndexFunc(value, unicode.IsSpace); stop >= 0 {
			value = value[:stop]
		}
		n, err := strconv.ParseFloat(string(value), 64)
		if err != nil || !validCount(n) {
			return errors.New("invalid processing histogram count")
		}
	}
	return nil
}

func bucketData(h *dto.Histogram) (Histogram, error) {
	if h == nil || h.SampleCount == nil {
		return Histogram{}, errors.New("missing processing histogram")
	}
	buckets := Histogram{Count: h.GetSampleCount()}
	if finite := len(h.GetBucket()) - 1; finite > 0 {
		// The final +Inf bucket must equal Count and is never plotted.
		buckets.Bounds = make([]float64, 0, finite)
		buckets.Cumulative = make([]uint64, 0, finite)
	}
	var last uint64
	bound := 0.
	for i, bucket := range h.GetBucket() {
		upper := bucket.GetUpperBound()
		count := bucket.GetCumulativeCount()
		if count < last || count > buckets.Count || !(upper > bound) {
			return Histogram{}, errors.New("invalid processing histogram")
		}
		if math.IsInf(upper, 1) {
			if i != len(h.Bucket)-1 || count != buckets.Count {
				return Histogram{}, errors.New("invalid final processing bucket")
			}
			return buckets, nil
		}
		buckets.Bounds = append(buckets.Bounds, upper)
		buckets.Cumulative = append(buckets.Cumulative, count)
		bound = upper
		last = count
	}
	return Histogram{}, errors.New("missing final processing bucket")
}

var requiredMetrics = []string{
	"nomarch_events_added_total", "nomarch_events_updated_total", "nomarch_events_completed_total",
	"nomarch_events_expired_total", "nomarch_events_incomplete_total", "nomarch_events_suppressed_total",
	"nomarch_queue_full_total", "nomarch_limit_rejected_total", "nomarch_unavailable_total",
	"nomarch_tracked_events", "nomarch_queued_batches", "nomarch_batch_processing_seconds",
}

var metricNames = append(slices.Clone(requiredMetrics),
	"nomarch_completion_logging_enabled", "nomarch_metadata_logging_enabled",
	"nomarch_tracking_limit_events", "nomarch_tracking_window_seconds")

func processReading(families map[string]*dto.MetricFamily) *Reading {
	result := &Reading{}
	for _, name := range []string{"process_cpu_seconds_total", "process_resident_memory_bytes", "process_start_time_seconds"} {
		metrics := families[name].GetMetric()
		if len(metrics) != 1 {
			continue
		}
		n, ok := scalar(metrics[0])
		if !ok {
			continue
		}
		switch name {
		case "process_cpu_seconds_total":
			result.CPU = &n
		case "process_resident_memory_bytes":
			if !validCount(n) {
				continue
			}
			b := uint64(n)
			result.RSS = &b
		case "process_start_time_seconds":
			result.Started = n
		}
	}
	return result
}

func decodeMetrics(data []byte) (*Reading, error) {
	if err := validateCounts(data); err != nil {
		return nil, err
	}
	// The Prometheus parser also handles Unicode, escaped
	// pipeline labels and histogram bucket labels in either order.
	parser := expfmt.NewTextParser(model.UTF8Validation)
	families, err := parser.TextToMetricFamilies(bytes.NewReader(data))
	if err != nil {
		return nil, errors.New("could not parse the Prometheus response")
	}
	result := processReading(families)
	result.Pipelines = make(map[string]*Pipeline)
	seen := make(map[string]uint32)
	for metricIndex, name := range metricNames {
		for _, sample := range families[name].GetMetric() {
			var pipeline string
			for _, label := range sample.Label {
				if label.GetName() == "pipeline" {
					pipeline = label.GetValue()
				}
			}
			if pipeline == "" {
				return nil, errors.New("a Nomarch metric has no pipeline label")
			}
			bit := uint32(1) << metricIndex
			if seen[pipeline]&bit != 0 {
				return nil, errors.New("duplicate series for a pipeline")
			}
			seen[pipeline] |= bit
			p := result.Pipelines[pipeline]
			if p == nil {
				p = &Pipeline{}
				result.Pipelines[pipeline] = p
			}
			if sample.Histogram != nil && name == "nomarch_batch_processing_seconds" {
				p.Batch, err = bucketData(sample.Histogram)
				if err != nil {
					return nil, err
				}
				continue
			}
			n, ok := scalar(sample)
			if name == "nomarch_tracking_limit_events" || name == "nomarch_tracking_window_seconds" {
				// An unsigned 64-bit setting can round up to 2^64 on the
				// wire. Keep the float and let the UI decline unsafe math.
				window := name == "nomarch_tracking_window_seconds"
				if !ok || sample.Gauge == nil || sample.Gauge.Value == nil || n != math.Trunc(n) || n > 1<<64 || window && n == 0 {
					return nil, errors.New("invalid pipeline tracking setting")
				}
				if window {
					p.TrackingWindow = sample.Gauge.Value
				} else {
					p.TrackingLimit = sample.Gauge.Value
				}
				continue
			}
			if !ok || !validCount(n) {
				return nil, errors.New("invalid pipeline counter or gauge")
			}
			value := uint64(n)
			switch name {
			case "nomarch_events_added_total":
				p.Added = value
			case "nomarch_events_updated_total":
				p.Updated = value
			case "nomarch_events_completed_total":
				p.Completed = value
			case "nomarch_events_expired_total":
				p.Expired = value
			case "nomarch_events_incomplete_total":
				p.Incomplete = value
			case "nomarch_events_suppressed_total":
				p.Suppressed = value
			case "nomarch_queue_full_total":
				p.QueueFull = value
			case "nomarch_limit_rejected_total":
				p.LimitRejected = value
			case "nomarch_unavailable_total":
				p.Unavailable = value
			case "nomarch_tracked_events":
				p.Tracked = value
			case "nomarch_queued_batches":
				p.Queued = value
			case "nomarch_completion_logging_enabled", "nomarch_metadata_logging_enabled":
				if sample.Gauge == nil || value > 1 {
					return nil, errors.New("invalid pipeline logging setting")
				}
				enabled := value == 1
				if name == "nomarch_completion_logging_enabled" {
					p.CompletionLogging = &enabled
				} else {
					p.MetadataLogging = &enabled
				}
			default:
				return nil, errors.New("unexpected processing histogram type")
			}
		}
	}
	if len(result.Pipelines) == 0 {
		return nil, errors.New("no Nomarch pipeline metrics found")
	}
	required := uint32(1<<len(requiredMetrics)) - 1
	for _, mask := range seen {
		if mask&required != required {
			return nil, errors.New("incomplete Nomarch metrics response")
		}
	}
	// Configurations with differing histogram layouts cannot safely be
	// combined into an overall percentile.
	var first []float64
	for _, p := range result.Pipelines {
		if first == nil {
			first = p.Batch.Bounds
		}
		if len(p.Batch.Bounds) == 0 || !slices.Equal(p.Batch.Bounds, first) {
			return nil, errors.New("inconsistent processing histogram buckets")
		}
	}
	return result, nil
}
