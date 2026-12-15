package main

import (
	"slices"
	"sort"
	"sync"
	"time"
)

const retention = time.Hour

type sample struct {
	*Reading
	breakBefore bool
}

// A single collector feeds all connected browsers. Readings become immutable
// on insertion. Copy the small list of pointers under lock, then calculate
// window statistics without blocking the next scrape.
type History struct {
	mu          sync.RWMutex
	interval    time.Duration
	entries     []sample
	lastAttempt time.Time
	problem     string
}

func (h *History) record(t time.Time, value *Reading, err error) {
	h.mu.Lock()
	defer h.mu.Unlock()
	h.lastAttempt = t
	if err != nil {
		h.problem = err.Error()
		return
	}
	if n := len(h.entries); n > 0 && !value.At.After(h.entries[n-1].At) {
		h.problem = "The collector clock moved backward"
		return
	}
	h.entries = append(h.entries, sample{value, h.problem != ""})
	h.problem = ""
	cutoff := value.At.Add(-retention - h.interval)
	for len(h.entries) > 0 && h.entries[0].At.Before(cutoff) {
		h.entries[0] = sample{}
		h.entries = h.entries[1:]
	}
}

type Stats struct {
	Counters
	Tracked      uint64   `json:"tracked"`
	Queued       uint64   `json:"queued"`
	Seconds      float64  `json:"seconds"`
	Rate         float64  `json:"rate"`
	CompleteRate float64  `json:"completeRate"`
	Batches      uint64   `json:"batches"`
	P95          *float64 `json:"p95"`
	Above        bool     `json:"above"`
	hist         []uint64
}

type Row struct {
	Stats
	Name       string      `json:"name"`
	Definition *Definition `json:"definition,omitempty"`
}

type Point struct {
	Time         int64   `json:"at"`
	Rate         float64 `json:"rate"`
	CompleteRate float64 `json:"completeRate"`
	Incomplete   uint64  `json:"incomplete"`
	Rejected     uint64  `json:"rejected"`
	Gap          bool    `json:"gap,omitempty"`
}

type View struct {
	Demo       bool     `json:"demo"`
	At         int64    `json:"at"`
	Attempt    int64    `json:"attempt"`
	Interval   int64    `json:"interval"`
	Range      int64    `json:"range"`
	Problem    string   `json:"problem,omitempty"`
	Version    string   `json:"version"`
	Grafana    string   `json:"grafana,omitempty"`
	Configured int      `json:"configured,omitempty"`
	Cores      *float64 `json:"cores"`
	RSS        *uint64  `json:"rss"`
	Started    float64  `json:"started"`
	Pipelines  []Row    `json:"pipelines"`
	Selected   string   `json:"selected"`
	Summary    Stats    `json:"summary"`
	Lifetime   Counters `json:"lifetime"`
	Points     []Point  `json:"points"`
	Gaps       int      `json:"gaps"`
	Log        LogInfo  `json:"log"`
}

func (a Counters) since(b Counters) (Counters, bool) {
	if a.Added < b.Added || a.Updated < b.Updated || a.Completed < b.Completed ||
		a.Expired < b.Expired || a.Incomplete < b.Incomplete || a.Suppressed < b.Suppressed ||
		a.QueueFull < b.QueueFull || a.LimitRejected < b.LimitRejected || a.Unavailable < b.Unavailable {
		return Counters{}, false
	}
	return Counters{
		Added: a.Added - b.Added, Updated: a.Updated - b.Updated, Completed: a.Completed - b.Completed,
		Expired: a.Expired - b.Expired, Incomplete: a.Incomplete - b.Incomplete, Suppressed: a.Suppressed - b.Suppressed,
		QueueFull: a.QueueFull - b.QueueFull, LimitRejected: a.LimitRejected - b.LimitRejected,
		Unavailable: a.Unavailable - b.Unavailable,
	}, true
}

func (c *Counters) add(d Counters) {
	c.Added += d.Added
	c.Updated += d.Updated
	c.Completed += d.Completed
	c.Expired += d.Expired
	c.Incomplete += d.Incomplete
	c.Suppressed += d.Suppressed
	c.QueueFull += d.QueueFull
	c.LimitRejected += d.LimitRejected
	c.Unavailable += d.Unavailable
}

func (c Counters) refused() uint64  { return c.QueueFull + c.LimitRejected + c.Unavailable }
func (c Counters) checkins() uint64 { return c.Added + c.Updated }

func (s *Stats) addBatch(now, prev Histogram) {
	s.Batches += now.Count - prev.Count
	if s.hist == nil {
		s.hist = make([]uint64, len(now.Bounds))
	}
	for i, value := range now.Cumulative {
		s.hist[i] += value - prev.Cumulative[i]
	}
}

func (s *Stats) finish(bounds []float64) {
	if s.Seconds > 0 {
		s.Rate = float64(s.checkins()) / s.Seconds
		s.CompleteRate = float64(s.Completed) / s.Seconds
	}
	if s.Batches == 0 {
		return
	}
	// Prometheus classic histograms have cumulative counts. Interpolate
	// inside the bucket containing the rank. The open-ended top bucket can
	// only tell us a lower bound, which the UI displays with a '>' sign.
	rank := .95 * float64(s.Batches)
	var base, previous float64
	for i, n := range s.hist {
		if float64(n) >= rank {
			p := base + (bounds[i]-base)*(rank-previous)/(float64(n)-previous)
			s.P95 = &p
			return
		}
		previous = float64(n)
		base = bounds[i]
	}
	s.P95 = &base
	s.Above = true
}

func compatible(now, prev Histogram, bounds []float64) bool {
	if now.Count < prev.Count || !slices.Equal(now.Bounds, bounds) || !slices.Equal(prev.Bounds, bounds) {
		return false
	}
	var last uint64
	for i, n := range now.Cumulative {
		if n < prev.Cumulative[i] {
			return false
		}
		d := n - prev.Cumulative[i]
		if d < last || d > now.Count-prev.Count {
			return false
		}
		last = d
	}
	return true
}

func (h *History) view(window time.Duration, selected string, config map[string]*Definition) View {
	h.mu.RLock()
	v := View{Interval: h.interval.Milliseconds(), Range: window.Milliseconds(), Problem: h.problem, Pipelines: []Row{}, Points: []Point{}}
	if !h.lastAttempt.IsZero() {
		v.Attempt = h.lastAttempt.UnixMilli()
	}
	entries := slices.Clone(h.entries)
	h.mu.RUnlock()
	if len(entries) == 0 {
		return v
	}
	latest := entries[len(entries)-1]
	v.At = latest.At.UnixMilli()
	v.Version = latest.Version
	v.RSS = latest.RSS
	v.Started = latest.Started
	v.Configured = len(config)
	if latest.Pipelines[selected] != nil {
		v.Selected = selected
	}
	var bounds []float64
	for name, current := range latest.Pipelines {
		bounds = current.Batch.Bounds
		v.Pipelines = append(v.Pipelines, Row{Name: name, Stats: Stats{Tracked: current.Tracked, Queued: current.Queued}, Definition: config[name]})
		if v.Selected == "" || v.Selected == name {
			// Source counters include traffic before the UI's first scrape.
			v.Lifetime.add(current.Counters)
			v.Summary.Tracked += current.Tracked
			v.Summary.Queued += current.Queued
		}
	}
	sort.Slice(v.Pipelines, func(i, j int) bool { return v.Pipelines[i].Name < v.Pipelines[j].Name })
	// Assign each delta to its end timestamp, like a report in the browser.
	// The first in-range sample needs its predecessor, even when the sample
	// interval does not divide the range evenly. Use the API's ms precision.
	cutoff := v.At - v.Range
	start := max(0, sort.Search(len(entries), func(i int) bool {
		return entries[i].At.UnixMilli() > cutoff
	})-1)
	for i := start + 1; i < len(entries); i++ {
		a, b := entries[i-1], entries[i]
		elapsed := b.At.Sub(a.At)
		gap := b.breakBefore || elapsed > h.interval*2 || a.Started != b.Started
		if !gap && i == len(entries)-1 && a.CPU != nil && b.CPU != nil && *b.CPU >= *a.CPU {
			use := (*b.CPU - *a.CPU) / elapsed.Seconds()
			v.Cores = &use
		}
		point := Point{Time: b.At.UnixMilli(), Gap: gap}
		// Discard an entire aggregate interval if a pipeline restarted.
		// A partial sum would look like a sudden drop in traffic.
		var combined Counters
		for j := range v.Pipelines {
			row := &v.Pipelines[j]
			prev, now := a.Pipelines[row.Name], b.Pipelines[row.Name]
			include := v.Selected == "" || v.Selected == row.Name
			if gap || prev == nil || now == nil || !compatible(now.Batch, prev.Batch, bounds) {
				if include {
					point.Gap = true
				}
				continue
			}
			delta, ok := now.Counters.since(prev.Counters)
			if !ok {
				if include {
					point.Gap = true
				}
				continue
			}
			row.Counters.add(delta)
			row.Seconds += elapsed.Seconds()
			row.addBatch(now.Batch, prev.Batch)
			if include {
				combined.add(delta)
			}
		}
		if point.Gap {
			v.Gaps++
		} else {
			v.Summary.Counters.add(combined)
			v.Summary.Seconds += elapsed.Seconds()
			for name, now := range b.Pipelines {
				if latest.Pipelines[name] != nil && (v.Selected == "" || v.Selected == name) {
					v.Summary.addBatch(now.Batch, a.Pipelines[name].Batch)
				}
			}
			point.Rate = float64(combined.checkins()) / elapsed.Seconds()
			point.CompleteRate = float64(combined.Completed) / elapsed.Seconds()
			point.Incomplete = combined.Incomplete
			point.Rejected = combined.refused()
		}
		v.Points = append(v.Points, point)
	}
	for i := range v.Pipelines {
		v.Pipelines[i].finish(bounds)
	}
	v.Summary.finish(bounds)
	return v
}
