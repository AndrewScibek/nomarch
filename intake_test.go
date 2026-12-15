package main

import (
	"encoding/json"
	"slices"
	"strings"
	"testing"
	"time"
)

func TestIntakeBarsUseOnlyCompleteIntervals(t *testing.T) {
	const s = time.Second
	h := &History{interval: 5 * s}
	boundary := time.Unix(1700000400, 0).UTC()
	sample := func(offset time.Duration, queue, limit, unavailable uint64) {
		at := boundary.Add(offset)
		h.record(at, &Reading{At: at, Pipelines: map[string]*Pipeline{
			"alpha": {Counters: Counters{QueueFull: queue}},
			"zeta":  {Counters: Counters{LimitRejected: limit, Unavailable: unavailable}},
		}}, nil)
	}
	sample(-10*s, 0, 0, 0)
	sample(-5*s, 1, 0, 1)
	sample(0, 3, 1, 1)
	// A reset in the second pipeline must discard the already staged
	// entries from the first, except when viewing the first by itself.
	sample(5*s, 20, 0, 0)
	sample(10*s, 21, 1, 0)
	sample(10*s+125*time.Millisecond, 21, 1, 1)

	end := boundary.UnixMilli()
	view := h.view(5*time.Minute, "", nil, true)
	want := []IntakeRow{
		{Through: end, Pipeline: "alpha", QueueFull: 3},
		{Through: end, Pipeline: "zeta", LimitRejected: 1, Unavailable: 1},
		{Through: end + 10000, Pipeline: "alpha", QueueFull: 1},
		{Through: end + 10000, Pipeline: "zeta", LimitRejected: 1},
		{Through: end + 10125, Pipeline: "zeta", Unavailable: 1},
	}
	if view.BarPeriod != 10000 || view.Gaps != 1 || view.Summary.refused() != 8 ||
		!slices.Equal(view.Intake, want) {
		t.Fatalf("unexpected intake bars (%d ms, %d gaps): %+v", view.BarPeriod, view.Gaps, view.Intake)
	}
	only := h.view(5*time.Minute, "alpha", nil, true)
	if only.Gaps != 0 || only.Summary.refused() != 21 || !slices.Equal(only.Intake, []IntakeRow{
		{Through: end, Pipeline: "alpha", QueueFull: 3},
		{Through: end + 10000, Pipeline: "alpha", QueueFull: 18},
	}) {
		t.Fatalf("selected pipeline lost its independent coverage: %+v", only.Intake)
	}
	for window, period := range map[time.Duration]int64{15 * time.Minute: 30000, time.Hour: 120000} {
		v := h.view(window, "", nil, true)
		if v.BarPeriod != period || len(v.Intake) != 4 || v.Intake[3] != (IntakeRow{
			Through: v.At, Pipeline: "zeta", LimitRejected: 1, Unavailable: 1,
		}) {
			t.Errorf("wrong %s bar grouping: %+v", window, v.Intake)
		}
	}
}

func TestIntakeOmitsQuietRangesAndBoundsSustainedIssues(t *testing.T) {
	for _, interval := range []time.Duration{2 * time.Second, 10500 * time.Millisecond, time.Minute} {
		h := &History{interval: interval}
		at := time.UnixMilli(1700000400123)
		add := func(rejected uint64) {
			h.record(at, &Reading{At: at, Pipelines: map[string]*Pipeline{
				"ingest": {Counters: Counters{LimitRejected: rejected}},
			}}, nil)
			at = at.Add(interval)
		}
		add(0)
		add(0)
		encoded, err := json.Marshal(h.view(5*time.Minute, "", nil, true))
		if err != nil || strings.Contains(string(encoded), `"intake"`) || strings.Contains(string(encoded), `"barPeriod"`) {
			t.Fatalf("quiet ranges should omit intake details: %s (%v)", encoded, err)
		}
		for i := 1; i <= int(2*time.Hour/interval); i++ {
			add(uint64(i))
		}
		for _, window := range []time.Duration{5 * time.Minute, 15 * time.Minute, time.Hour} {
			v := h.view(window, "", nil, true)
			period := max(((interval.Milliseconds()+999)/1000)*1000, window.Milliseconds()/30)
			if v.BarPeriod != period || len(v.Intake) > 31 {
				t.Fatalf("excessive detail for %s at %s: %d bars, period %d", window, interval, len(v.Intake), v.BarPeriod)
			}
			var sum uint64
			for _, row := range v.Intake {
				if row.Through > v.At || row.Through <= v.At-v.Range || row.Pipeline != "ingest" || row.LimitRejected == 0 {
					t.Fatalf("unexpected range or pipeline: %+v", row)
				}
				sum += row.LimitRejected
			}
			if sum != v.Summary.LimitRejected || sum != uint64(len(v.Points)) {
				t.Fatalf("intake details %d differ from counter %d or points %d", sum, v.Summary.LimitRejected, len(v.Points))
			}
		}
	}
}
