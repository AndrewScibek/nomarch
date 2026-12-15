package main

import (
	"encoding/json"
	"slices"
	"strings"
	"testing"
	"time"
)

func TestBatchBarsRespectWeightedTotalsGapsAndFilters(t *testing.T) {
	const second = time.Second
	h := &History{interval: 5 * second}
	origin := time.Unix(1700000400, 0)
	record := func(offset time.Duration, first, firstBatches, other, otherBatches uint64) {
		at := origin.Add(offset)
		h.record(at, &Reading{At: at, Pipelines: map[string]*Pipeline{
			"alpha": {Counters: Counters{Added: first, QueueFull: first}, Batch: testBatch(firstBatches, firstBatches, firstBatches)},
			"beta":  {Counters: Counters{Updated: other}, Batch: testBatch(otherBatches, otherBatches, otherBatches)},
		}}, nil)
	}
	record(-10*second, 0, 0, 0, 0)
	record(-5*second, 2, 1, 6, 1)
	record(0, 12, 5, 6, 1)
	// A counter reset in beta invalidates this interval only in the combined view.
	record(5*second, 80, 20, 0, 0)
	record(10*second, 99, 21, 2, 1)
	record(10125*time.Millisecond, 100, 22, 2, 1)
	end := origin.UnixMilli()
	whole := h.view(5*time.Minute, "", nil, true)
	want := []BatchBar{
		{Through: end, Checkins: 18, Batches: 6},
		{Through: end + 10000, Checkins: 21, Batches: 2},
		{Through: end + 10125, Checkins: 1, Batches: 1},
	}
	if whole.Gaps != 1 || whole.BarPeriod != 10000 || !slices.Equal(whole.BatchBars, want) {
		t.Fatalf("combined range mismatch: %+v", whole)
	}
	if whole.Summary.checkins() != 40 || whole.Summary.Batches != 9 || whole.Summary.refused() != 32 {
		t.Fatalf("rejected batches leaked into totals: %+v", whole.Summary)
	}
	selected := h.view(5*time.Minute, "alpha", nil, true)
	want[0] = BatchBar{Through: end, Checkins: 12, Batches: 5}
	want[1] = BatchBar{Through: end + 10000, Checkins: 87, Batches: 16}
	if selected.Gaps != 0 || !slices.Equal(selected.BatchBars, want) {
		t.Fatalf("wrong selected bars: %+v", selected.BatchBars)
	}
}

func TestBatchBarsAreBoundedAndAbsentWhenIdle(t *testing.T) {
	for _, interval := range []time.Duration{2 * time.Second, 10500 * time.Millisecond, time.Minute} {
		h := &History{interval: interval}
		at := time.UnixMilli(1700000400123)
		record := func(n uint64) {
			h.record(at, &Reading{At: at, Pipelines: map[string]*Pipeline{
				"orders": {Counters: Counters{Added: 3 * n, Updated: n}, Batch: testBatch(n, n, n)},
			}}, nil)
			at = at.Add(interval)
		}
		record(20)
		record(20)
		quiet := h.view(time.Hour, "", nil, true)
		encoded, err := json.Marshal(quiet)
		if err != nil || strings.Contains(string(encoded), "batchBars") || quiet.Lifetime.Batches != 20 {
			t.Fatalf("quiet range: %s, %v", encoded, err)
		}
		for i := 1; i <= int(2*time.Hour/interval); i++ {
			record(uint64(i + 20))
		}
		for _, window := range []time.Duration{5 * time.Minute, 15 * time.Minute, time.Hour} {
			v := h.view(window, "", nil, true)
			if len(v.BatchBars) > 31 || len(v.BatchBars) == 0 || v.BarPeriod < interval.Milliseconds() || len(v.Intake) != 0 {
				t.Fatalf("%s at %s: %d columns, period %d", window, interval, len(v.BatchBars), v.BarPeriod)
			}
			var checks, batches uint64
			var end int64
			for _, bar := range v.BatchBars {
				if bar.Through <= end || bar.Through > v.At || bar.Checkins != 4*bar.Batches {
					t.Fatalf("invalid column: %+v", bar)
				}
				end = bar.Through
				checks += bar.Checkins
				batches += bar.Batches
			}
			if checks != v.Summary.checkins() || batches != v.Summary.Batches || end != v.At {
				t.Fatalf("columns disagree with summary: %d/%d vs %+v", checks, batches, v.Summary)
			}
		}
	}
}

func TestDemoBatchesNeverCombineServices(t *testing.T) {
	for _, s := range scenarios {
		if updates, batches := s.observations(1, nil, 0); updates+1 != uint64(len(s.steps)) || batches != updates+1 {
			t.Fatalf("%s: %d updates in %d requests for one event", s.name, updates, batches)
		}
		for _, missing := range s.missing {
			updates, batches := s.observations(1, &Report{Missing: missing}, 0)
			expected := uint64(len(s.steps) - len(missing))
			if s.name == "tenant-onboarding" {
				expected++
			}
			if updates+1 != expected || batches != expected {
				t.Fatalf("%s with %v missing: %d updates in %d requests, want %d", s.name, missing, updates, batches, expected)
			}
		}
	}
	webhook := scenario{name: "webhook-delivery", steps: []string{"persisted", "published", "effect-committed"}}
	for _, tc := range []struct {
		minutes time.Duration
		batches uint64
	}{{5, 4}, {6, 25}, {7, 25}, {8, 4}} {
		// 66 first-service reports include two retries. The other two send 64 each.
		if updates, batches := webhook.observations(64, nil, tc.minutes*time.Minute); updates != 130 || batches != tc.batches {
			t.Fatalf("minute %d: updates=%d batches=%d", tc.minutes, updates, batches)
		}
	}
}
