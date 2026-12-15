package main

import (
	"errors"
	"reflect"
	"testing"
	"time"
)

// Exercise both calculations over the same immutable samples. Replaying
// a range always checks each pipeline in each interval independently.
func TestVerifiedHistoryMatchesReplay(t *testing.T) {
	h := History{interval: 5 * time.Second}
	at := time.Unix(1700000000, 817345678)
	var generation float64 = 1
	for i := 0; i < 80; i++ {
		at = at.Add(h.interval + time.Duration(i%3-1)*time.Microsecond)
		if i%17 == 3 {
			h.record(at.Add(-time.Second), nil, errors.New("scrape failed"))
		}
		if i%19 == 5 {
			at = at.Add(11 * time.Second)
		}
		if i%20 == 0 {
			generation++
		}
		n := uint64(i % 20)
		cpu := float64(n)
		item := &Reading{At: at, Started: generation, CPU: &cpu, Pipelines: map[string]*Pipeline{
			"alpha": {Counters: Counters{Added: n, Completed: n, QueueFull: n / 2}, Batch: testBatch(n, 2*n, 3*n)},
			"beta": {Counters: Counters{Added: 1<<54 + n, Updated: n * 7, Incomplete: n / 3,
				LimitRejected: n / 2, Unavailable: n / 4}, Batch: testBatch(n, 2*n, n*4)},
		}}
		h.record(at, item, nil)
		if i > 0 && !h.entries[i].verified {
			t.Fatalf("unexpected fallback at sample %d", i)
		}
	}
	compareHistoryReplay(t, &h)
}

func compareHistoryReplay(t *testing.T, h *History) {
	t.Helper()
	slow := History{interval: h.interval, lastAttempt: h.lastAttempt}
	for _, s := range h.entries {
		snapshot := *s
		snapshot.verified = false
		slow.entries = append(slow.entries, &snapshot)
	}
	for _, span := range []time.Duration{time.Second, 15 * time.Second, 3 * time.Minute, 5 * time.Minute, 15 * time.Minute, time.Hour} {
		for _, filter := range []string{"", "alpha", "beta", "missing"} {
			for _, charts := range []bool{true, false} {
				got := h.view(span, filter, nil, charts)
				want := slow.view(span, filter, nil, charts)
				if !reflect.DeepEqual(got, want) {
					t.Fatalf("changed view for span %s, filter %q, charts %t\ngot %+v\nwant %+v", span, filter, charts, got, want)
				}
			}
		}
	}
}

func TestHistoryDoesNotSkipAnIntermediateReset(t *testing.T) {
	h := History{interval: 5 * time.Second}
	for i, n := range []uint64{100, 110, 0, 120, 130} {
		at := time.Unix(1700000000+int64(i*5), 0)
		h.record(at, &Reading{At: at, Pipelines: map[string]*Pipeline{
			"alpha": {Counters: Counters{Added: n}},
			"beta":  {Counters: Counters{Added: uint64(i)}},
		}}, nil)
	}
	if h.entries[2].verified {
		t.Fatal("a counter reset cannot use endpoint subtraction")
	}
	for _, charts := range []bool{false, true} {
		all := h.view(time.Minute, "", nil, charts)
		if all.Gaps != 1 || all.Summary.Added != 143 || all.Pipelines[1].Added != 4 ||
			all.RecentGaps[0].Reason != "counter" || all.RecentGaps[0].Pipeline != "alpha" {
			t.Fatalf("reset hidden by later activity: %+v", all)
		}
		recent := h.view(10*time.Second, "alpha", nil, charts)
		if recent.Gaps != 0 || recent.Summary.Added != 130 {
			t.Fatalf("reset before the window contaminated its totals: %+v", recent)
		}
	}
}

// Make the first and last readings look compatible. Attribution crosses
// both a 30-second chart boundary and the change back to the live layout.
func TestHistoryMixesVerifiedAndReplayedIntervals(t *testing.T) {
	for _, fault := range []string{"missing", "renamed", "bounds", "reset", "buckets"} {
		t.Run(fault, func(t *testing.T) {
			h := History{interval: 5 * time.Second}
			start := time.Unix(1700000001, 0)
			for i := 0; i < 65; i++ {
				at := start.Add(time.Duration(i)*h.interval + time.Duration(i*i)*time.Microsecond)
				n := uint64((i + 1) * 10)
				rows := map[string]*Pipeline{
					"alpha": {Counters: Counters{Added: n, QueueFull: n / 10}, Batch: testBatch(n, n*2, n*3)},
					"beta":  {Counters: Counters{Added: n, Updated: n * 3, LimitRejected: n / 20}, Batch: testBatch(n, n*2, n*3)},
				}
				if i >= 15 && i < 30 {
					switch fault {
					case "missing":
						delete(rows, "beta")
					case "renamed":
						rows["gamma"] = rows["beta"]
						delete(rows, "beta")
					case "bounds":
						for _, p := range rows {
							p.Batch.Bounds[0] = .002
						}
					case "reset":
						rows["beta"].Added -= 155
					case "buckets":
						rows["beta"].Batch.Cumulative[1] -= 15
					}
				}
				if i == 43 {
					h.record(at.Add(-time.Second), nil, errors.New("missed"))
				}
				h.record(at, &Reading{At: at, Pipelines: rows}, nil)
			}
			if !h.entries[14].verified || h.entries[15].verified || !h.entries[64].verified {
				t.Fatal("fixture did not cross a verification boundary")
			}
			compareHistoryReplay(t, &h)
		})
	}
}
