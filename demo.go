package main

import (
	"context"
	"fmt"
	"math"
	"slices"
	"time"
)

// Demo runs without an upstream, a config file or a log. It feeds the
// same history calculation as live mode. A failed scrape never selects it.
type Demo struct {
	tick    int
	step    time.Duration
	started float64
	cpu     float64
	config  map[string]*Definition
	latest  map[string]*Pipeline
	windows map[string]*demoWindow
	reports *ReportLog
}

// Keep one count per sample, plus a possible loss, until the configured
// deadline. Even a completed ID stays tracked until its window expires.
type demoBatch struct {
	added uint64
	loss  *Report
}

type demoWindow struct {
	batches []demoBatch
	carry   float64
}

type scenario struct {
	name     string
	volume   float64 // average new attempts per second
	window   uint64  // seconds
	every    time.Duration
	steps    []string
	optional string
	parallel bool
	missing  [][]string
}

var scenarios = []scenario{
	{name: "catalog-change", volume: 810, window: 90, every: 65 * time.Second,
		steps: []string{"published", "cache-invalidated", "search-visible"}, optional: "analytics", parallel: true,
		missing: [][]string{{"cache-invalidated"}, {"search-visible"}}},
	{name: "webhook-delivery", volume: 1120, window: 120, every: 153 * time.Second,
		steps:   []string{"persisted", "published", "effect-committed"},
		missing: [][]string{{"effect-committed"}}},
	{name: "saas-export", volume: 38, window: 900, every: 231 * time.Second,
		steps: []string{"accepted", "rendered", "stored", "downloadable"}, optional: "notified",
		missing: [][]string{{"downloadable"}, {"stored", "downloadable"}}},
	{name: "tenant-onboarding", volume: 145, window: 300, every: 185 * time.Second,
		steps: []string{"workspace-created", "schema-ready", "owner-access"}, optional: "welcome-email", parallel: true,
		missing: [][]string{{"owner-access"}}},
	{name: "github-checks", volume: 4, window: 1200, every: 260 * time.Second,
		steps: []string{"started", "rust-passed", "python-passed"}, parallel: true,
		missing: [][]string{{"python-passed"}, {"rust-passed"}, {"rust-passed", "python-passed"}}},
	{name: "k8s-rollout", volume: .15, window: 600, every: 366 * time.Second,
		steps:   []string{"applied", "rollout-ready", "route-verified"},
		missing: [][]string{{"route-verified"}, {"rollout-ready", "route-verified"}}},
	{name: "release-candidate", volume: .35, window: 1800, every: 417 * time.Second,
		steps:   []string{"built", "signed", "published", "smoke-passed"},
		missing: [][]string{{"smoke-passed"}, {"published", "smoke-passed"}}},
	{name: "scheduled-backup", volume: .05, window: 3600, every: 433 * time.Second,
		steps:   []string{"expected", "job-complete", "restore-verified"},
		missing: [][]string{{"restore-verified"}, {"job-complete", "restore-verified"}}},
}

func (s scenario) definition() *Definition {
	cap := uint64(10000 * math.Ceil(float64(s.window)*s.volume*1.65/10000))
	def := &Definition{Name: s.name, Window: s.window, MaxTracked: &cap}
	for j, name := range s.steps {
		children := []string{}
		if s.parallel && j == 0 {
			children = slices.Clone(s.steps[1:])
		} else if !s.parallel && j+1 < len(s.steps) {
			children = append(children, s.steps[j+1])
		}
		def.Services = append(def.Services, Service{Name: name, Required: true, Children: children})
	}
	if s.optional != "" {
		parent := 0
		if !s.parallel {
			parent = len(s.steps) - 2
		}
		def.Services[parent].Children = append(def.Services[parent].Children, s.optional)
		def.Services = append(def.Services, Service{Name: s.optional, Children: []string{}})
	}
	return def
}

func newDemo(now time.Time, h *History, log *ReportLog) *Demo {
	log.status("", false)
	// Prime even the longest window before the visible hour begins.
	steps := int(2 * retention / h.interval)
	d := &Demo{step: h.interval, config: map[string]*Definition{}, latest: map[string]*Pipeline{},
		windows: map[string]*demoWindow{}, reports: log, started: float64(now.Add(-time.Duration(steps) * h.interval).Unix())}
	for _, s := range scenarios {
		d.config[s.name] = s.definition()
		samples := (time.Duration(s.window)*time.Second + d.step - 1) / d.step
		d.windows[s.name] = &demoWindow{batches: make([]demoBatch, samples)}
		d.latest[s.name] = &Pipeline{Batch: Histogram{Bounds: []float64{.00001, .00005, .0001, .0005, .001, .005, .01, .05, 1}, Cumulative: make([]uint64, 9)}}
	}
	for offset := steps; offset >= 0; offset-- {
		at := now.Add(-time.Duration(offset) * h.interval)
		r, _ := d.Read(context.Background(), at)
		if now.Sub(at) <= retention+h.interval {
			h.record(at, r, nil)
		}
	}
	return d
}

// Make the missed check-ins deterministic so every example can be inspected
// in a 15-minute view at any supported sample interval.
func (d *Demo) failure(s scenario, i int) *Report {
	elapsed := time.Duration(d.tick)*d.step + time.Duration(i)*17*time.Second
	attempt := elapsed / s.every
	if attempt == (elapsed-d.step)/s.every {
		return nil
	}
	missing := s.missing[int(attempt)%len(s.missing)]
	var mask uint32
	for j, name := range s.steps {
		if !slices.Contains(missing, name) {
			mask |= 1 << j
		}
	}
	if s.name == "tenant-onboarding" {
		// The welcome message arrived, even though access never did.
		mask |= 1 << len(s.steps)
	}
	return &Report{
		Pipeline: s.name, Missing: missing,
		ID:   fmt.Sprintf("%08x-0137-4000-a084-%012x", uint32(d.tick*104729), d.tick*13+i),
		Mask: fmt.Sprintf("0b%032b", mask),
	}
}

// Rounding each bucket independently on every sample puts every one-batch
// interval in the same slow bucket. Distribute the remainder over a fixed
// sequence instead so quiet deployments exercise the fast buckets too.
func demoBatches(h *Histogram, batches uint64) {
	percent := [...]uint64{1, 5, 10, 42, 75, 97, 99, 100, 100}
	for j, cut := range percent {
		h.Cumulative[j] += batches / 100 * cut
	}
	for i := uint64(0); i < batches%100; i++ {
		rank := (h.Count + i) * 71 % 100
		for j, cut := range percent {
			if rank < cut {
				h.Cumulative[j]++
			}
		}
	}
	h.Count += batches
}

// Each request names one service. Model a short period of smaller webhook
// requests without changing the number of events the workers observe.
func (s scenario) observations(added uint64, loss *Report, elapsed time.Duration) (updates, batches uint64) {
	size := uint64(64)
	if s.name == "webhook-delivery" && elapsed%(8*time.Minute) >= 6*time.Minute {
		size = 8
	}
	var checkins uint64
	for i, step := range s.steps {
		count := added
		if i == 0 {
			count += added / 30 // Retries at the first service.
		}
		if loss != nil && slices.Contains(loss.Missing, step) {
			count--
		}
		checkins += count
		batches += (count + size - 1) / size
	}
	if loss != nil && s.name == "tenant-onboarding" {
		// The optional welcome message uses its own service and request.
		checkins++
		batches++
	}
	return checkins - added, batches
}

func (d *Demo) Read(_ context.Context, at time.Time) (*Reading, error) {
	d.tick++
	phase := float64(d.tick) * d.step.Seconds() / 5
	d.cpu += (.27 + .06*math.Sin(phase/8)) * d.step.Seconds()
	cpu := d.cpu
	rss := uint64(35<<20) + uint64(2e6*(1+math.Sin(phase/17)))
	r := &Reading{At: at, Version: "demo", Started: d.started, CPU: &cpu, RSS: &rss, Pipelines: map[string]*Pipeline{}}
	var reports []Report
	for i, s := range scenarios {
		p := *d.latest[s.name]
		p.Batch.Cumulative = slices.Clone(p.Batch.Cumulative)
		window := d.windows[s.name]
		slot := &window.batches[(d.tick-1)%len(window.batches)]
		p.Tracked -= slot.added
		p.Expired += slot.added
		if slot.loss != nil {
			p.Incomplete++
			slot.loss.At = at.UnixMilli()
			reports = append(reports, *slot.loss)
		}

		shift := float64(i) * .63
		wave := 1 + .11*math.Sin(phase/7+shift) + .08*math.Sin(phase/2.3+shift) + .05*math.Cos(phase*1.7+shift)
		surge := math.Max(0, math.Cos(phase*.12+shift)-.85) * 1.9
		window.carry += s.volume * (wave + surge) * d.step.Seconds()
		added := uint64(window.carry)
		window.carry -= float64(added)
		loss := d.failure(s, i)
		if loss != nil {
			added = max(added, 1)
		}
		*slot = demoBatch{added: added, loss: loss}
		elapsed := time.Duration(d.tick) * d.step
		updates, batches := s.observations(added, loss, elapsed)
		p.Added += added
		p.Completed += added
		if loss != nil {
			p.Completed--
		}
		p.Updated += updates
		p.Tracked += added
		p.Queued = min(added, uint64(math.Max(0, math.Floor(2*math.Sin(phase/3+shift)+surge*8))))
		// A short backlog can fill a queue and drain between scrapes.
		// The rejected requests never enter the active ID window.
		if elapsed/(4*time.Minute) != (elapsed-d.step)/(4*time.Minute) {
			switch s.name {
			case "webhook-delivery":
				p.QueueFull += 3
			case "catalog-change":
				if elapsed/(8*time.Minute) != (elapsed-d.step)/(8*time.Minute) {
					p.QueueFull++
				}
			}
		}
		demoBatches(&p.Batch, batches)
		r.Pipelines[s.name] = &p
		d.latest[s.name] = &p
	}
	d.reports.add(reports)
	return r, nil
}

// The demo gives its release failures the same UUID across stages. The
// earlier passes are examples drawn from the existing completion totals.
// Expiry times are whole windows after the release reached the failed stage.
func (d *dashboard) demoLookup(id string) lookupResult {
	res := lookupResult{Rows: []lookupRow{}}
	for _, loss := range d.reports.recent() {
		if loss.ID != id {
			continue
		}
		passed := func(pipeline string, at int64, mask uint32) {
			res.Rows = append(res.Rows, lookupRow{Completed: true, Report: Report{
				Pipeline: pipeline, ID: id, At: at, Mask: fmt.Sprintf("0b%032b", mask),
			}})
		}
		if loss.Pipeline == "k8s-rollout" || loss.Pipeline == "release-candidate" {
			start := loss.At - 1000*int64(d.config[loss.Pipeline].Window)
			passed("github-checks", start-120000, 7)
			if loss.Pipeline == "k8s-rollout" {
				passed("release-candidate", start-30000, 15)
			}
		}
		res.Rows = append(res.Rows, lookupRow{Report: loss})
		break
	}
	return res
}
