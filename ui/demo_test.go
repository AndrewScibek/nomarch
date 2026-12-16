package main

import (
	"context"
	"slices"
	"sort"
	"strconv"
	"strings"
	"testing"
	"time"
)

type demoExpectation struct {
	window uint64
	graph  []string
	masks  map[string]uint64
}

// The service order determines mask bits. A question mark marks an optional
// service, and an arrow lists the next services shown in the dashboard.
var demoExpectations = map[string]demoExpectation{
	"tenant-onboarding": {300, []string{
		"workspace-created>schema-ready,owner-access,welcome-email", "schema-ready", "owner-access", "welcome-email?",
	}, map[string]uint64{"owner-access": 0b1011}},
	"saas-export": {900, []string{
		"accepted>rendered", "rendered>stored", "stored>downloadable,notified", "downloadable", "notified?",
	}, map[string]uint64{"downloadable": 0b0111, "stored,downloadable": 0b0011}},
	"webhook-delivery": {120, []string{
		"persisted>published", "published>effect-committed", "effect-committed",
	}, map[string]uint64{"effect-committed": 0b011}},
	"catalog-change": {90, []string{
		"published>cache-invalidated,search-visible,analytics", "cache-invalidated", "search-visible", "analytics?",
	}, map[string]uint64{"cache-invalidated": 0b0101, "search-visible": 0b0011}},
	"release-candidate": {1800, []string{
		"built>signed", "signed>published", "published>smoke-passed", "smoke-passed",
	}, map[string]uint64{"smoke-passed": 0b0111, "published,smoke-passed": 0b0011}},
	"github-checks": {1200, []string{
		"started>rust-passed,python-passed", "rust-passed", "python-passed",
	}, map[string]uint64{"python-passed": 0b011, "rust-passed": 0b101, "rust-passed,python-passed": 0b001}},
	"k8s-rollout": {600, []string{
		"applied>rollout-ready", "rollout-ready>route-verified", "route-verified",
	}, map[string]uint64{"route-verified": 0b011, "rollout-ready,route-verified": 0b001}},
	"scheduled-backup": {3600, []string{
		"expected>job-complete", "job-complete>restore-verified", "restore-verified",
	}, map[string]uint64{"restore-verified": 0b011, "job-complete,restore-verified": 0b001}},
}

func demoServiceGraph(services []Service) []string {
	var graph []string
	for _, svc := range services {
		node := svc.Name
		if !svc.Required {
			node += "?"
		}
		if len(svc.Children) > 0 {
			node += ">" + strings.Join(svc.Children, ",")
		}
		graph = append(graph, node)
	}
	return graph
}

func checkDemoTotals(t *testing.T, h *History, d *Demo, log *ReportLog) {
	t.Helper()
	last := h.entries[len(h.entries)-1]
	var allLifetime Totals
	var tracked uint64
	for name, want := range demoExpectations {
		def := d.config[name]
		p := last.Pipelines[name]
		if def == nil || p == nil {
			t.Fatalf("%s missing from configuration or samples", name)
		}
		if def.Name != name || def.Window != want.window || !slices.Equal(demoServiceGraph(def.Services), want.graph) {
			t.Errorf("%s definition = %+v, want window %d and graph %v", name, def, want.window, want.graph)
		}
		if p.Added == 0 || p.Expired == 0 || p.Tracked == 0 || def.MaxTracked == nil || p.Tracked > *def.MaxTracked {
			t.Errorf("%s does not have active, bounded tracking: %+v", name, p.Counters)
		}
		if p.Expired+p.Tracked != p.Added || p.Completed+p.Incomplete > p.Added ||
			p.Added-(p.Completed+p.Incomplete) > p.Tracked || p.Incomplete > p.Expired ||
			p.Suppressed != 0 || p.LimitRejected != 0 || p.Unavailable != 0 {
			t.Errorf("%s inconsistent lifetime counts: %+v, tracked=%d", name, p.Counters, p.Tracked)
		}

		if (p.QueueFull > 0) != (name == "webhook-delivery" || name == "catalog-change") {
			t.Errorf("%s unexpected queue refusals: %d", name, p.QueueFull)
		}

		// The last sample at or before the deadline marks the cumulative
		// boundary between expired IDs and IDs still inside the window.
		cutoff := last.At.Add(-time.Duration(want.window) * time.Second)
		baseline := sort.Search(len(h.entries), func(i int) bool { return h.entries[i].At.After(cutoff) }) - 1
		if baseline < 0 {
			t.Fatalf("%s has no history before cutoff %s", name, cutoff)
		}
		if expired := h.entries[baseline].Pipelines[name].Added; p.Expired != expired {
			t.Errorf("%s expired=%d, want %d IDs at cutoff", name, p.Expired, expired)
		}
		allLifetime.add(p.Counters)
		allLifetime.Batches += p.Batch.Count
		tracked += p.Tracked
	}
	lifetime := h.view(time.Hour, "", d.config, true)
	if lifetime.Lifetime != allLifetime || lifetime.Summary.Tracked != tracked {
		t.Errorf("aggregate lifetime or retained IDs wrong: %+v tracked=%d", lifetime.Lifetime, lifetime.Summary.Tracked)
	}
	reports := log.recent()
	info := log.infoSnapshot()
	if !info.Enabled || info.Partial || info.Problem != "" || info.Count != len(reports) ||
		uint64(info.Count) != allLifetime.Incomplete {
		t.Fatalf("retained reports = %+v with %d rows, lifetime incomplete=%d", info, len(reports), allLifetime.Incomplete)
	}
	ids := make(map[string]bool, len(reports))
	for _, report := range reports {
		want, exists := demoExpectations[report.Pipeline].masks[strings.Join(report.Missing, ",")]
		mask, err := strconv.ParseUint(strings.TrimPrefix(report.Mask, "0b"), 2, 32)
		if !exists || !strings.HasPrefix(report.Mask, "0b") || len(report.Mask) != 34 || err != nil || mask != want {
			t.Errorf("unexpected demo loss or service mask: %+v, want mask %#b", report, want)
		}
		if report.ID == "" || ids[report.ID] || report.At > last.At.UnixMilli() {
			t.Errorf("empty, reused or future report: %+v", report)
		}
		ids[report.ID] = true
	}
}

func checkDemoRanges(t *testing.T, h *History, d *Demo, log *ReportLog, now time.Time) {
	t.Helper()
	reports := log.recent()
	// The picker uses the full set of retained reports even on a five-minute chart.
	// Every advertised variant should have a recent UUID to open.
	for name, want := range demoExpectations {
		for missing := range want.masks {
			if !slices.ContainsFunc(reports, func(r Report) bool {
				return r.Pipeline == name && r.At > now.Add(-time.Hour).UnixMilli() &&
					strings.Join(r.Missing, ",") == missing
			}) {
				t.Errorf("demo example %s missing %s has no recent report", name, missing)
			}
		}
	}
	for _, window := range []time.Duration{5 * time.Minute, 15 * time.Minute, time.Hour} {
		// The browser filters reports on their timestamp against the
		// selected range, independent of the metrics sampling interval.
		counts := map[string]uint64{}
		cutoff := now.Add(-window).UnixMilli()
		for _, report := range reports {
			if report.At > cutoff && report.At <= now.UnixMilli() {
				counts[report.Pipeline]++
			}
		}
		var aggregate Counters
		var allLosses uint64
		for name := range demoExpectations {
			v := h.view(window, name, d.config, true)
			p := d.latest[name]
			if v.Gaps != 0 || v.Summary.Seconds == 0 || v.Selected != name ||
				v.Lifetime.Counters != p.Counters || v.Lifetime.Batches != p.Batch.Count ||
				v.Summary.Tracked != p.Tracked || v.Summary.Expired < v.Summary.Incomplete {
				t.Errorf("%s %s invalid view: gaps=%d tracked=%d seconds=%g lifetime=%+v summary=%+v",
					window, name, v.Gaps, v.Summary.Tracked, v.Summary.Seconds, v.Lifetime, v.Summary.Counters)
			}
			if v.Summary.Incomplete != counts[name] {
				t.Errorf("%s %s at %s metrics incomplete=%d, log reports=%d",
					window, name, now.Format(time.RFC3339), v.Summary.Incomplete, counts[name])
			}
			if window == 15*time.Minute && counts[name] == 0 {
				t.Errorf("%s has no inspectable loss in the recent 15 minutes", name)
			}
			aggregate.add(v.Summary.Counters)
			allLosses += counts[name]
		}
		all := h.view(window, "", d.config, true)
		var refused uint64
		for _, row := range all.Intake {
			refused += row.QueueFull
		}
		if refused == 0 || refused != all.Summary.refused() {
			t.Errorf("demo intake bars at %s sum to %d, expected %d", window, refused, all.Summary.refused())
		}
		if all.Gaps != 0 || all.Summary.Counters != aggregate || all.Summary.Incomplete != allLosses {
			t.Errorf("%s at %s aggregate gaps=%d incomplete=%d, want %d log reports and per-pipeline totals %+v",
				window, now.Format(time.RFC3339), all.Gaps, all.Summary.Incomplete, allLosses, aggregate)
		}
	}
}

func TestDemoScenarios(t *testing.T) {
	for _, interval := range []time.Duration{2 * time.Second, 5 * time.Second, 7 * time.Second, time.Minute} {
		t.Run(interval.String(), func(t *testing.T) {
			now := time.Unix(1700000000, 0).UTC()
			h := &History{interval: interval}
			log := &ReportLog{}
			d := newDemo(now, h, log)
			if len(d.config) != len(demoExpectations) {
				t.Fatalf("got %d demo scenarios, want %d", len(d.config), len(demoExpectations))
			}
			checkDemoTotals(t, h, d, log)
			checkDemoRanges(t, h, d, log, now)
			// Exercise the rolling window after the seeded hour, as well
			// as the first view a browser receives on startup.
			for step := 0; step < 12; step++ {
				now = now.Add(interval)
				reading, err := d.Read(context.Background(), now)
				if err != nil {
					t.Fatal(err)
				}
				h.record(now, reading, nil)
			}
			checkDemoTotals(t, h, d, log)
			checkDemoRanges(t, h, d, log, now)
		})
	}
}
