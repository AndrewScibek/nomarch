package main

import (
	"errors"
	"reflect"
	"testing"
	"time"
)

func TestRecentGapsKeepTheMostRecentIntervalsAndReasons(t *testing.T) {
	base := time.UnixMilli(1_700_000_000_125)
	history := &History{interval: 5 * time.Second}
	at := func(seconds int) time.Time { return base.Add(time.Duration(seconds) * time.Second) }
	record := func(s int, start float64, good, other *Pipeline) {
		rows := map[string]*Pipeline{"alpha": good}
		if other != nil {
			rows["zulu"] = other
		}
		history.record(at(s), &Reading{At: at(s), Started: start, Pipelines: rows}, nil)
	}
	pipeline := func(n uint64) *Pipeline {
		return &Pipeline{Counters: Counters{Added: n}, Batch: testBatch(n, n, n)}
	}
	record(0, 1, pipeline(10), pipeline(10))
	record(5, 1, pipeline(11), pipeline(11))
	if initial := history.view(time.Hour, "", nil, true); initial.Gaps != 0 || initial.RecentGaps != nil {
		t.Fatalf("extra details for continuous history: %+v", initial.RecentGaps)
	}
	// Restart, missed poll and long delay coincide. Prefer the start time.
	history.record(at(10), nil, errors.New("sensitive scrape detail"))
	record(20, 2, pipeline(12), pipeline(12))
	history.record(at(25), nil, errors.New("sensitive scrape detail"))
	record(35, 2, pipeline(13), pipeline(13))
	record(46, 2, pipeline(14), nil)
	record(51, 2, pipeline(15), pipeline(15))
	record(56, 2, pipeline(16), pipeline(14))
	reset := pipeline(17)
	reset.Updated = 8
	record(61, 2, reset, pipeline(18))
	// Two failures in one interval. Attribute the first in name order.
	record(66, 2, pipeline(18), pipeline(16))
	record(71, 2, pipeline(19), pipeline(17))

	expected := []SampleGap{
		{From: at(61).UnixMilli(), To: at(66).UnixMilli(), Reason: "counter", Pipeline: "alpha", Affected: 2},
		{From: at(51).UnixMilli(), To: at(56).UnixMilli(), Reason: "histogram", Pipeline: "zulu", Affected: 1},
		{From: at(46).UnixMilli(), To: at(51).UnixMilli(), Reason: "missing", Pipeline: "zulu", Affected: 1},
		{From: at(35).UnixMilli(), To: at(46).UnixMilli(), Reason: "delay"},
		{From: at(20).UnixMilli(), To: at(35).UnixMilli(), Reason: "scrape"},
		{From: at(5).UnixMilli(), To: at(20).UnixMilli(), Reason: "restart"},
	}
	for _, charts := range []bool{true, false} {
		all := history.view(time.Hour, "", nil, charts)
		if !reflect.DeepEqual(all.RecentGaps, expected) || all.Gaps != len(expected) || all.Summary.Seconds != 15 {
			t.Fatalf("charts %v, unexpected gaps %+v, seconds %v", charts, all.RecentGaps, all.Summary.Seconds)
		}
		selected := history.view(time.Hour, "alpha", nil, charts)
		if selected.Gaps != 4 || selected.RecentGaps[0].Affected != 1 || selected.RecentGaps[0].Pipeline != "alpha" {
			t.Fatalf("other pipeline affected selection: %+v", selected.RecentGaps)
		}
	}
	mismatch := pipeline(18)
	mismatch.Batch.Bounds[1] = .02
	record(76, 2, pipeline(20), mismatch)
	record(81, 2, pipeline(21), pipeline(19))
	all := history.view(time.Hour, "", nil, false)
	if all.Gaps != 8 || len(all.RecentGaps) != 6 || all.RecentGaps[5] != expected[3] || all.RecentGaps[0].Reason != "buckets" || all.RecentGaps[1].Reason != "buckets" {
		t.Fatalf("wrong retained gaps: %+v", all.RecentGaps)
	}
	recent := history.view(5*time.Second, "", nil, true)
	if recent.Gaps != 1 || len(recent.RecentGaps) != 1 || recent.RecentGaps[0] != all.RecentGaps[0] || recent.Points[0].Time != recent.RecentGaps[0].To {
		t.Fatalf("wrong interval at cutoff: %+v", recent.RecentGaps)
	}
}

// Matches the timeline in Nomarch's investigation guide. Check-ins on
// either side of the gap contribute to the range and its denominator.
func TestInterruptedCheckInRate(t *testing.T) {
	h := History{interval: 5 * time.Second}
	start := time.Unix(1700000000, 0)
	for step, count := range []uint64{100, 110, 0, 150, 155} {
		at := start.Add(time.Duration(step) * h.interval)
		if step == 2 {
			h.record(at, nil, errors.New("read failed"))
			continue
		}
		h.record(at, &Reading{At: at, Pipelines: map[string]*Pipeline{
			"webhooks": {Counters: Counters{Added: count}, Batch: testBatch(count, count, count)},
		}}, nil)
	}
	for _, charts := range []bool{true, false} {
		v := h.view(5*time.Minute, "", nil, charts)
		if v.Lifetime.Added != 155 || v.Summary.Added != 15 || v.Summary.Seconds != 10 || v.Summary.Rate != 1.5 ||
			len(v.RecentGaps) != 1 || v.RecentGaps[0].Reason != "scrape" || v.RecentGaps[0].To-v.RecentGaps[0].From != 10_000 {
			t.Fatalf("unexpected interval after a failed scrape: %+v", v)
		}
	}
}
