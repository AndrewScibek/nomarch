package main

import (
	"context"
	"fmt"
	"math"
	"slices"
	"time"
)

// Demo runs without an upstream, a config file or a log. Each sample adds
// counter deltas and reports together, then goes through the live history
// calculation. A failed live scrape never selects this source.
type Demo struct {
	tick    int
	step    time.Duration
	started float64
	cpu     float64
	config  map[string]*Definition
	latest  map[string]*Pipeline
	reports *ReportLog
}

var scenarios = []struct {
	name   string
	volume float64
	window uint64
	steps  []string
}{
	{"catalog-change", 810, 90, []string{"published", "cache-invalidated", "search-visible"}},
	{"webhook-delivery", 1120, 120, []string{"persisted", "published", "effect-committed"}},
	{"saas-export", 38, 900, []string{"accepted", "rendered", "stored", "downloadable"}},
	{"tenant-onboarding", 145, 300, []string{"workspace-created", "schema-ready", "owner-access"}},
	{"github-checks", 4, 1200, []string{"started", "rust-passed", "python-passed"}},
	{"k8s-rollout", 1, 600, []string{"applied", "rollout-ready", "route-verified"}},
}

func newDemo(now time.Time, h *History, log *ReportLog) *Demo {
	log.status("", false)
	d := &Demo{step: h.interval, config: map[string]*Definition{}, latest: map[string]*Pipeline{}, reports: log, started: float64(now.Add(-retention).Unix())}
	for _, s := range scenarios {
		cap := uint64(10000 * math.Ceil(float64(s.window)*s.volume*1.65/10000))
		def := &Definition{Name: s.name, Window: s.window, MaxTracked: &cap}
		for j, name := range s.steps {
			children := []string{}
			if j+1 < len(s.steps) {
				children = append(children, s.steps[j+1])
			}
			def.Services = append(def.Services, Service{Name: name, Required: true, Children: children})
		}
		if s.name == "catalog-change" || s.name == "tenant-onboarding" || s.name == "github-checks" {
			def.Services[0].Children = slices.Clone(s.steps[1:])
			def.Services[1].Children = []string{}
		}
		optional := map[string]string{"catalog-change": "analytics", "tenant-onboarding": "welcome-email", "saas-export": "notified"}
		if extra := optional[s.name]; extra != "" {
			parent := 0
			if s.name == "saas-export" {
				parent = 2
			}
			def.Services[parent].Children = append(def.Services[parent].Children, extra)
			def.Services = append(def.Services, Service{Name: extra, Children: []string{}})
		}
		d.config[s.name] = def
		d.latest[s.name] = &Pipeline{Batch: Histogram{Bounds: []float64{.00001, .00005, .0001, .0005, .001, .005, .01, .05, 1}, Cumulative: make([]uint64, 9)}}
	}
	for offset := retention / h.interval * h.interval; offset >= 0; offset -= h.interval {
		at := now.Add(-offset)
		r, _ := d.Read(context.Background(), at)
		h.record(at, r, nil)
	}
	return d
}

func (d *Demo) Read(_ context.Context, at time.Time) (*Reading, error) {
	d.tick++
	phase := float64(d.tick) * d.step.Seconds() / 5
	d.cpu += (.27 + .06*math.Sin(phase/8)) * d.step.Seconds()
	cpu := d.cpu
	rss := uint64(35<<20) + uint64(2e6*(1+math.Sin(phase/17)))
	r := &Reading{At: at, Version: "demo", Started: d.started, CPU: &cpu, RSS: &rss, Pipelines: map[string]*Pipeline{}}
	for i, s := range scenarios {
		prev := d.latest[s.name]
		p := *prev
		p.Batch.Cumulative = append([]uint64{}, prev.Batch.Cumulative...)
		shift := float64(i) * .63
		// Smooth load changes with a short, recurring surge.
		wave := 1 + .11*math.Sin(phase/7+shift) + .08*math.Sin(phase/2.3+shift) + .05*math.Cos(phase*1.7+shift)
		surge := math.Max(0, math.Cos(phase*.12+shift)-.85) * 1.9
		rate := s.volume * (wave + surge)
		added := uint64(math.Round(rate * d.step.Seconds()))
		updates := added*uint64(len(s.steps)-1) + added/30
		tracked := uint64(s.volume * float64(s.window) * (1 + .08*math.Sin(phase/11+shift)))
		if tracked > p.Tracked+added {
			tracked = p.Tracked + added
		}
		expired := p.Tracked + added - tracked
		p.Added += added
		p.Updated += updates
		p.Tracked = tracked
		p.Expired += expired
		p.Queued = uint64(math.Max(0, math.Floor(2*math.Sin(phase/3+shift)+surge*8)))
		var losses uint64
		if expired > 0 && ((i == 0 && d.tick%13 == 0) || (i == 3 && d.tick%37 == 0)) {
			losses = 1
			missing := len(s.steps) - 1
			if i == 0 && d.tick%2 == 0 {
				missing = 1
			}
			d.reports.add([]Report{{
				At: at.UnixMilli(), Pipeline: s.name, Missing: []string{s.steps[missing]},
				ID:   fmt.Sprintf("%08x-0137-4000-a084-%012x", uint32(d.tick*104729), d.tick*13+i),
				Mask: fmt.Sprintf("0b%032b", ((1<<len(s.steps))-1)&^(1<<missing)),
			}})
		}
		p.Incomplete += losses
		p.Completed += added - losses
		batches := 1 + (added+updates)/64
		p.Batch.Count += batches
		for j, percent := range []uint64{1, 5, 10, 42, 75, 97, 99, 100, 100} {
			p.Batch.Cumulative[j] += batches * percent / 100
		}
		r.Pipelines[s.name] = &p
		d.latest[s.name] = &p
	}
	return r, nil
}
