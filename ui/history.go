package main

import (
	"slices"
	"sort"
	"strings"
	"sync"
	"time"
)

const retention = time.Hour

// An interval ending inside the window needs its preceding reading,
// even when it arrived up to two poll periods before the cutoff.
func maxSampleDelay(interval time.Duration) time.Duration { return 2 * interval }

type sample struct {
	*Reading
	missed   bool   // at least one collection attempt failed before this reading
	gap      bool   // every pipeline must skip this interval
	verified bool   // all pipelines have compatible names, buckets and deltas, or share the gap
	refusals bool   // at least one pipeline needs intake details
	activity volume // aggregate chart counts for a verified interval
}

// A single collector feeds all connected browsers. Readings become immutable
// on insertion. Copy the small list of pointers under lock, then calculate
// window statistics without blocking the next scrape.
type History struct {
	mu          sync.RWMutex
	interval    time.Duration
	entries     []*sample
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
	s := &sample{Reading: value, missed: h.problem != ""}
	if n := len(h.entries); n > 0 {
		s.index(h.entries[n-1], h.interval)
	}
	h.entries = append(h.entries, s)
	h.problem = ""
	cutoff := value.At.Add(-retention - maxSampleDelay(h.interval))
	for len(h.entries) > 0 && h.entries[0].At.Before(cutoff) {
		h.entries[0] = nil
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
	PipelineSettings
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

// Store only affected pipelines. A sustained refusal costs at most one
// row per pipeline per visible bar, even at the fastest polling rate.
type IntakeRow struct {
	Through       int64  `json:"through"`
	Pipeline      string `json:"pipeline"`
	QueueFull     uint64 `json:"queueFull"`
	LimitRejected uint64 `json:"limitRejected"`
	Unavailable   uint64 `json:"unavailable"`
}

type Totals struct {
	Counters
	Batches uint64 `json:"batches"`
}

// Keep the numerator and denominator together so unequal requests have
// the right weight. At most 31 clock-aligned columns intersect a range.
type BatchBar struct {
	Through  int64  `json:"through"`
	Checkins uint64 `json:"checkins"`
	Batches  uint64 `json:"batches"`
}

// AtMost[i] counts batches processed in at most UpperSeconds[i] seconds.
// Summary.Batches includes the open-ended bucket above the last bound.
type BatchTimings struct {
	UpperSeconds []float64 `json:"upperSeconds"`
	AtMost       []uint64  `json:"atMost"`
}

// SampleGap describes one excluded interval. Only the first affected
// pipeline in name order is named. Count each interval once regardless
// of how many pipelines could not supply a valid delta.
type SampleGap struct {
	From     int64  `json:"from"`
	To       int64  `json:"to"`
	Reason   string `json:"reason"`
	Pipeline string `json:"pipeline,omitempty"`
	Affected int    `json:"affected,omitempty"`
}

type View struct {
	Demo       bool        `json:"demo"`
	At         int64       `json:"at"`
	Attempt    int64       `json:"attempt"`
	Interval   int64       `json:"interval"`
	Range      int64       `json:"range"`
	Problem    string      `json:"problem,omitempty"`
	Version    string      `json:"version"`
	Grafana    string      `json:"grafana,omitempty"`
	Configured int         `json:"configured,omitempty"`
	Cores      *float64    `json:"cores"`
	RSS        *uint64     `json:"rss"`
	Started    float64     `json:"started"`
	Pipelines  []Row       `json:"pipelines"`
	Selected   string      `json:"selected"`
	Summary    Stats       `json:"summary"`
	Lifetime   Totals      `json:"lifetime"`
	Points     []Point     `json:"points"`
	BarPeriod  int64       `json:"barPeriod,omitempty"`
	BatchBars  []BatchBar  `json:"batchBars,omitempty"`
	Intake     []IntakeRow `json:"intake,omitempty"`
	Gaps       int         `json:"gaps"`
	RecentGaps []SampleGap `json:"recentGaps,omitempty"`
	Log        LogInfo     `json:"log"`
	Comparison *LogInfo    `json:"comparison,omitempty"`

	ProcessBars []ProcessBar  `json:"processBars,omitempty"`
	Timings     *BatchTimings `json:"timings,omitempty"`
}

func (v *View) skip(point *Point, from time.Time, reason, pipeline string) {
	const keep = 6
	if !point.Gap {
		point.Gap = true
		v.Gaps++
		if v.RecentGaps == nil {
			v.RecentGaps = make([]SampleGap, 0, keep)
		}
		if len(v.RecentGaps) < keep {
			v.RecentGaps = v.RecentGaps[:len(v.RecentGaps)+1]
		}
		copy(v.RecentGaps[1:], v.RecentGaps)
		v.RecentGaps[0] = SampleGap{From: from.UnixMilli(), To: point.Time, Reason: reason, Pipeline: pipeline}
	}
	if pipeline != "" {
		v.RecentGaps[0].Affected++
	}
}

// Use the same right-closed intervals as the chart. A sample on a clock
// boundary belongs to the interval ending there. Clip the newest bar.
func (v *View) barEnd(at int64) int64 {
	if v.BarPeriod == 0 {
		v.BarPeriod = max(1000, (v.Interval+999)/1000*1000, v.Range/30)
	}
	through := at - at%v.BarPeriod
	if through < at {
		through += v.BarPeriod
	}
	return min(v.At, through)
}

func (v *View) addBatches(at int64, checkins, batches uint64) {
	if v.BatchBars == nil {
		v.BatchBars = make([]BatchBar, 0, min(31, cap(v.Points)))
	}
	n := len(v.BatchBars)
	if n == 0 || at > v.BatchBars[n-1].Through {
		v.BatchBars = append(v.BatchBars, BatchBar{Through: v.barEnd(at)})
	}
	bar := &v.BatchBars[len(v.BatchBars)-1]
	bar.Checkins += checkins
	bar.Batches += batches
}

func (v *View) addIntake(at int64, changes []IntakeRow, positions map[string]int) {
	through := v.barEnd(at)
	for _, change := range changes {
		index, ok := positions[change.Pipeline]
		if !ok || v.Intake[index].Through != through {
			change.Through = through
			positions[change.Pipeline] = len(v.Intake)
			v.Intake = append(v.Intake, change)
			continue
		}
		row := &v.Intake[index]
		row.QueueFull += change.QueueFull
		row.LimitRejected += change.LimitRejected
		row.Unavailable += change.Unavailable
	}
}

func (a *Counters) since(b *Counters) (Counters, bool) {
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

func (s *Stats) addBatch(now, prev *Histogram) {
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

// A reading with different bucket boundaries breaks both adjacent
// intervals, just like an absent pipeline. Check each sample once.
func matchingBuckets(p *Pipeline, bounds []float64) *Pipeline {
	if p == nil || !slices.Equal(p.Batch.Bounds, bounds) {
		return nil
	}
	return p
}

func compatible(now, prev *Histogram) bool {
	if now.Count < prev.Count {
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

func (h *History) view(window time.Duration, selected string, config map[string]*Definition, charts bool) View {
	v, _ := h.snapshot(window, selected, config, charts)
	return v
}

// Return the same immutable samples used for the summary so process charts
// cannot advance one scrape ahead of the rest of the Connection page.
func (h *History) snapshot(window time.Duration, selected string, config map[string]*Definition, charts bool) (View, []*sample) {
	h.mu.RLock()
	v := View{Interval: h.interval.Milliseconds(), Range: window.Milliseconds(), Problem: h.problem, Pipelines: []Row{}, Points: []Point{}}
	if !h.lastAttempt.IsZero() {
		v.Attempt = h.lastAttempt.UnixMilli()
	}
	if len(h.entries) == 0 {
		h.mu.RUnlock()
		return v, nil
	}
	// Copy only samples in the selected range and the predecessor needed
	// for the first delta. Use the same end timestamp and ms precision as
	// the report filter in the browser.
	latest := h.entries[len(h.entries)-1]
	v.At = latest.At.UnixMilli()
	cutoff := v.At - v.Range
	start := max(0, sort.Search(len(h.entries), func(i int) bool {
		return h.entries[i].At.UnixMilli() > cutoff
	})-1)
	entries := slices.Clone(h.entries[start:])
	h.mu.RUnlock()

	if charts {
		v.Points = make([]Point, 0, len(entries)-1)
	}
	v.Pipelines = make([]Row, 0, len(latest.Pipelines))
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
		v.Pipelines = append(v.Pipelines, Row{
			Name: name, Definition: config[name], PipelineSettings: current.PipelineSettings,
			Stats: Stats{Tracked: current.Tracked, Queued: current.Queued},
		})
		if v.Selected == "" || v.Selected == name {
			// Source counters include traffic before the UI's first scrape.
			v.Lifetime.add(current.Counters)
			v.Lifetime.Batches += current.Batch.Count
			v.Summary.Tracked += current.Tracked
			v.Summary.Queued += current.Queued
		}
	}
	slices.SortFunc(v.Pipelines, func(a, b Row) int { return strings.Compare(a.Name, b.Name) })
	if n := len(entries); n > 1 {
		a, b := entries[n-2], entries[n-1]
		if cpu, seconds := b.cpuSince(a); seconds > 0 {
			use := cpu / seconds
			v.Cores = &use
		}
	}
	v.Summary.hist = make([]uint64, len(bounds))
	v.accumulate(entries, bounds, charts)
	for i := range v.Pipelines {
		v.Pipelines[i].finish(bounds)
	}
	v.Summary.finish(bounds)
	return v, entries
}

// Rebuild each interval when a reading is missing or a counter or
// histogram resets. An unaffected pipeline keeps its own measurements.
func (v *View) replay(entries []*sample, bounds []float64, charts bool, chart *chartBuilder) {
	// Each interval ends where the next one starts.
	// Carry the lookup forward, including nil when a pipeline disappeared.
	previous := make([]*Pipeline, len(v.Pipelines))
	for j := range v.Pipelines {
		previous[j] = matchingBuckets(entries[0].Pipelines[v.Pipelines[j].Name], bounds)
	}
	// Stage each interval's histogram alongside its counters. Any selected
	// pipeline can invalidate the interval, including the last one visited.
	buckets := make([]uint64, len(bounds))

	for i := 1; i < len(entries); i++ {
		a, b := entries[i-1], entries[i]
		elapsed := b.At.Sub(a.At)
		point := Point{Time: b.At.UnixMilli()}
		if b.gap {
			v.skip(&point, a.At, b.gapReason(a), "")
		}
		// Discard an entire aggregate interval if a pipeline restarted.
		// A partial sum would look like a sudden drop in traffic.
		clear(buckets)
		combined := Stats{hist: buckets}
		for j := range v.Pipelines {
			row := &v.Pipelines[j]
			prev, now := previous[j], matchingBuckets(b.Pipelines[row.Name], bounds)
			previous[j] = now
			include := v.Selected == "" || v.Selected == row.Name
			if b.gap {
				continue
			}
			if prev == nil || now == nil || !compatible(&now.Batch, &prev.Batch) {
				if include {
					reason := "histogram"
					if prev == nil || now == nil {
						reason = "buckets"
						if a.Pipelines[row.Name] == nil || b.Pipelines[row.Name] == nil {
							reason = "missing"
						}
					}
					v.skip(&point, a.At, reason, row.Name)
				}
				continue
			}
			delta, ok := now.Counters.since(&prev.Counters)
			if !ok {
				if include {
					v.skip(&point, a.At, "counter", row.Name)
				}
				continue
			}
			row.Counters.add(delta)
			row.Seconds += elapsed.Seconds()
			row.addBatch(&now.Batch, &prev.Batch)
			if include && !point.Gap {
				combined.Counters.add(delta)
				combined.addBatch(&now.Batch, &prev.Batch)
				if charts && delta.refused() != 0 {
					chart.observe(row.Name, delta)
				}
			}
		}
		if !point.Gap {
			v.Summary.Counters.add(combined.Counters)
			v.Summary.Seconds += elapsed.Seconds()
			v.Summary.Batches += combined.Batches
			for k, delta := range buckets {
				v.Summary.hist[k] += delta
			}
			if charts {
				chart.draw(v, point.Time, elapsed.Seconds(), volume{
					checkins: combined.checkins(), completed: combined.Completed,
					incomplete: combined.Incomplete, batches: combined.Batches,
				})
			}
		} else if charts {
			chart.changes = chart.changes[:0]
			v.Points = append(v.Points, point)
		}
	}
}

// Stage attribution until every selected pipeline has supplied a valid
// change. A gap can be discovered after an earlier row reports refusals.
type chartBuilder struct {
	changes   []IntakeRow
	positions map[string]int
}

func (c *chartBuilder) observe(name string, d Counters) {
	c.changes = append(c.changes, IntakeRow{Pipeline: name, QueueFull: d.QueueFull,
		LimitRejected: d.LimitRejected, Unavailable: d.Unavailable})
}

func (c *chartBuilder) draw(v *View, at int64, seconds float64, n volume) {
	point := Point{Time: at, Rate: float64(n.checkins) / seconds,
		CompleteRate: float64(n.completed) / seconds, Incomplete: n.incomplete}
	if n.batches != 0 || n.checkins != 0 {
		v.addBatches(at, n.checkins, n.batches)
	}
	if len(c.changes) > 0 {
		if c.positions == nil {
			c.positions = make(map[string]int)
		}
		for _, r := range c.changes {
			point.Rejected += r.QueueFull + r.LimitRejected + r.Unavailable
		}
		v.addIntake(at, c.changes, c.positions)
		c.changes = c.changes[:0]
	}
	v.Points = append(v.Points, point)
}
