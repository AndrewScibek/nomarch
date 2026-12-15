package main

import (
	"errors"
	"net/http"
	"reflect"
	"testing"
	"time"
)

func TestProcessHistoryUsesOneSnapshotAndTimeWeightedCPU(t *testing.T) {
	h := &History{interval: 5 * time.Second}
	start := time.Unix(1700000400, 0)
	record := func(offset int, cpu float64, rss uint64, added uint64) {
		at := start.Add(time.Duration(offset) * time.Second)
		h.record(at, &Reading{At: at, Started: 1, CPU: &cpu, RSS: &rss,
			Pipelines: map[string]*Pipeline{"p": {Counters: Counters{Added: added}}}}, nil)
	}
	record(-10, 1, 200, 6)
	record(-9, 4, 300, 7)
	record(0, 5, 100, 2) // pipeline counter reset, process remains valid
	record(5, 5, 0, 2)   // zero RSS and zero CPU are measurements
	d := dashboard{history: h, reports: &ReportLog{}}
	handler := d.routes()
	get := func(mode string) View {
		return dashboardJSON[View](t, dashboardRequest(handler, http.MethodGet, "/api/state?range=5m&view="+mode))
	}
	got := get("process")
	end := start.UnixMilli()
	want := []ProcessBar{
		{Through: end - 10000, Samples: 1, RSS: 200, RSSSamples: 1},
		{Through: end, Samples: 2, CPUSeconds: 4, Seconds: 10, CPUIntervals: 2, RSS: 300, RSSSamples: 2},
		{Through: end + 5000, Samples: 1, Seconds: 5, CPUIntervals: 1, RSSSamples: 1},
	}
	if got.BarPeriod != 10000 || !reflect.DeepEqual(got.ProcessBars, want) || got.Gaps != 1 {
		t.Fatalf("got bars %+v, period %d, gaps %d", got.ProcessBars, got.BarPeriod, got.Gaps)
	}
	got.ProcessBars, got.BarPeriod = nil, 0
	if !reflect.DeepEqual(got, get("summary")) || get("full").ProcessBars != nil {
		t.Fatal("process history changed the underlying dashboard summary or leaked into full view")
	}
	if rec := dashboardRequest(handler, http.MethodGet, "/api/state?view=process&pipeline=p"); rec.Code != 400 {
		t.Fatalf("process values cannot be attributed to a pipeline, got %d", rec.Code)
	}
}

func TestProcessHistoryDoesNotBridgeInvalidIntervals(t *testing.T) {
	h := &History{interval: 5 * time.Second}
	start := time.Unix(1700000400, 0)
	record := func(offset int, started int, cpu int, rss int) {
		at := start.Add(time.Duration(offset) * time.Second)
		r := &Reading{At: at, Started: float64(started), Pipelines: map[string]*Pipeline{"p": {}}}
		if cpu >= 0 {
			n := float64(cpu)
			r.CPU = &n
		}
		if rss >= 0 {
			n := uint64(rss)
			r.RSS = &n
		}
		h.record(at, r, nil)
	}
	record(0, 1, 20, 2)
	record(5, 1, 21, 3)
	h.record(start.Add(6*time.Second), nil, errors.New("test scrape failed"))
	record(10, 1, 50, 4)
	record(15, 2, 80, 5) // restart, with a larger counter than before
	record(20, 2, 79, 6) // CPU reset
	record(25, 2, -1, 7) // absent CPU
	record(30, 2, 83, -1)
	record(35, 2, 84, -1)
	record(50, 2, 99, 10) // delayed
	d := dashboard{history: h, reports: &ReportLog{}}
	rec := dashboardRequest(d.routes(), http.MethodGet, "/api/state?range=5m&view=process")
	v := dashboardJSON[View](t, rec)
	if len(v.ProcessBars) != 6 || v.Cores != nil || v.RSS == nil || *v.RSS != 10 {
		t.Fatalf("invalid last sample: %+v", v)
	}
	for i, b := range v.ProcessBars {
		wantCPU := i == 1 || i == 4
		wantGap := i == 1 || i == 2 || i == 5
		if (b.CPUIntervals == 1) != wantCPU || (b.Seconds == 5) != wantCPU || (b.CPUSeconds == 1) != wantCPU || b.Gap != wantGap {
			t.Fatalf("bar %d bridged an interruption or lost an interval: %+v", i, b)
		}
	}
	if v.ProcessBars[3].RSSSamples != 1 || v.ProcessBars[3].RSS != 7 || v.ProcessBars[4].RSSSamples != 0 {
		t.Fatalf("RSS shared CPU validity: %+v", v.ProcessBars)
	}
}

func TestProcessBarsBoundedAndExcludePredecessor(t *testing.T) {
	start := time.UnixMilli(1700000400123)
	for _, step := range []time.Duration{time.Second, 10500 * time.Millisecond, time.Minute} {
		h := &History{interval: step}
		for i := 0; i <= int(time.Hour/step); i++ {
			at := start.Add(time.Duration(i) * step)
			cpu := float64(i)
			rss := uint64(5000 - i)
			h.record(at, &Reading{At: at, CPU: &cpu, RSS: &rss, Pipelines: map[string]*Pipeline{"p": {}}}, nil)
		}
		d := dashboard{history: h, reports: &ReportLog{}}
		for _, span := range []string{"5m", "15m", "1h"} {
			rec := dashboardRequest(d.routes(), http.MethodGet, "/api/state?view=process&range="+span)
			v := dashboardJSON[View](t, rec)
			if n := len(v.ProcessBars); n == 0 || n > 31 || v.BarPeriod < step.Milliseconds() {
				t.Fatalf("%s, %s got %d columns", step, span, n)
			}
			want := 0
			var maxRSS uint64
			for _, s := range h.entries {
				if s.At.UnixMilli() > v.At-v.Range {
					want++
					maxRSS = max(maxRSS, *s.RSS)
				}
			}
			samples, intervals := 0, 0
			var last int64
			for _, b := range v.ProcessBars {
				if b.Through <= last || b.Through > v.At || b.RSS > maxRSS || b.Gap {
					t.Fatalf("invalid bounds %+v", b)
				}
				last = b.Through
				samples += b.Samples
				intervals += b.CPUIntervals
			}
			if samples != want || intervals != min(want, len(h.entries)-1) || last != v.At {
				t.Fatalf("%s, %s samples %d/%d, intervals %d, end %d/%d", span, step, samples, want, intervals, last, v.At)
			}
		}
	}
}

func TestHistoryKeepsTheFirstValidIntervalForAnHour(t *testing.T) {
	end := time.Unix(1700000400, 987654)
	cutoff := end.Add(-time.Hour)
	for _, tc := range []struct {
		name    string
		lead    time.Duration
		seconds float64
	}{
		{"jitter", 6 * time.Second, 8},
		{"exactly two intervals", 8 * time.Second, 10},
		{"past cutoff with a recorded gap", 18 * time.Second, 0},
	} {
		t.Run(tc.name, func(t *testing.T) {
			h := &History{interval: 5 * time.Second}
			record := func(at time.Time, n, rss uint64) {
				cpu := float64(n)
				h.record(at, &Reading{At: at, Started: 1, CPU: &cpu, RSS: &rss,
					Pipelines: map[string]*Pipeline{"p": {Counters: Counters{Added: n}}}}, nil)
			}
			record(cutoff.Add(-tc.lead), 10, 9000)
			record(cutoff.Add(2*time.Second), 18, 500)
			record(end, 20, 300)
			v, entries := h.snapshot(time.Hour, "", nil, true)
			v.addProcess(entries)
			if len(v.ProcessBars) != 2 {
				t.Fatalf("got %d bars", len(v.ProcessBars))
			}
			first := v.ProcessBars[0]
			if first.RSS != 500 || first.RSSSamples != 1 || first.Samples != 1 || first.Seconds != tc.seconds ||
				first.Gap != (tc.seconds == 0) || v.Summary.Seconds != tc.seconds {
				t.Fatalf("unexpected first bar %+v, observed %v", first, v.Summary.Seconds)
			}
			if tc.seconds > 0 {
				if first.CPUSeconds != 8 || first.CPUIntervals != 1 || v.Summary.Added != 8 || len(v.Points) != 2 || v.Points[0].Gap {
					t.Fatalf("missing pre-window baseline %+v, %d added, points %+v", first, v.Summary.Added, v.Points)
				}
			} else if first.CPUIntervals != 0 || v.Summary.Added != 0 || len(entries) != 2 {
				t.Fatalf("expired baseline retained or used %+v, %d samples", first, len(entries))
			}
		})
	}
}
