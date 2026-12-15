package main

import (
	"slices"
	"time"
)

// The four counts needed to draw one chart point. A refusal also needs
// per-pipeline attribution, so keep a flag to revisit just those pairs.
type volume struct {
	checkins, completed, incomplete, batches uint64
}

func (s *sample) gapReason(prev *sample) string {
	if s.Started != prev.Started {
		return "restart"
	}
	if s.missed {
		return "scrape"
	}
	return "delay"
}

// Check all adjacent counters and buckets before using endpoint deltas.
// An intermediate reset can be invisible by the last sample. Even across
// a gap the sets of names and bucket boundaries must match to use this
// shortcut. Otherwise the view must replay the individual pipelines.
func (s *sample) index(prev *sample, interval time.Duration) {
	s.gap = s.missed || s.At.Sub(prev.At) > maxSampleDelay(interval) || s.Started != prev.Started
	if len(s.Pipelines) != len(prev.Pipelines) {
		return
	}
	var reference *Histogram
	for name, now := range s.Pipelines {
		old := prev.Pipelines[name]
		if old == nil || !slices.Equal(now.Batch.Bounds, old.Batch.Bounds) {
			return
		}
		if reference == nil {
			reference = &now.Batch
		} else if !slices.Equal(reference.Bounds, now.Batch.Bounds) {
			return
		}
		if s.gap {
			continue
		}
		delta, ok := now.Counters.since(&old.Counters)
		if !ok || !compatible(&now.Batch, &old.Batch) {
			return
		}
		s.activity.checkins += delta.checkins()
		s.activity.completed += delta.Completed
		s.activity.incomplete += delta.Incomplete
		s.activity.batches += now.Batch.Count - old.Batch.Count
		s.refusals = s.refusals || delta.refused() != 0
	}
	s.verified = true
}

// The sum of consecutive counter differences equals the last reading
// minus the first. Each cumulative histogram bucket obeys the same rule.
func (v *View) addRun(first, last *sample) {
	if first == last {
		return
	}
	for j := range v.Pipelines {
		row := &v.Pipelines[j]
		a, b := first.Pipelines[row.Name], last.Pipelines[row.Name]
		delta, _ := b.Counters.since(&a.Counters)
		row.Counters.add(delta)
		row.addBatch(&b.Batch, &a.Batch)
		if v.Selected == "" || v.Selected == row.Name {
			v.Summary.Counters.add(delta)
			v.Summary.addBatch(&b.Batch, &a.Batch)
		}
	}
}

// Use long stretches of compatible samples even when one pipeline
// changes mid-window. Only the latest layout supplies the displayed rows.
// Keep small fragments in the replay to avoid repeatedly setting it up.
func (v *View) accumulate(entries []*sample, bounds []float64, charts bool) {
	const minInteriorRun = 8
	var chart chartBuilder
	pending := 0
	for end := 0; end+1 < len(entries); {
		if !entries[end+1].verified {
			end++
			continue
		}
		start := end
		for end+1 < len(entries) && entries[end+1].verified {
			end++
		}
		// A run ending at the latest reading shares its layout by
		// construction. Interior runs may use an earlier configuration.
		if end+1 < len(entries) && (end-start < minInteriorRun || !v.sameLayout(entries[start], bounds)) {
			continue
		}
		if pending < start {
			v.replay(entries[pending:start+1], bounds, charts, &chart)
		}
		v.sumRuns(entries[start:end+1], charts, &chart)
		pending = end
	}
	if pending+1 < len(entries) {
		v.replay(entries[pending:], bounds, charts, &chart)
	}
}

func (v *View) sameLayout(s *sample, bounds []float64) bool {
	if len(s.Pipelines) != len(v.Pipelines) {
		return false
	}
	for i := range v.Pipelines {
		if matchingBuckets(s.Pipelines[v.Pipelines[i].Name], bounds) == nil {
			return false
		}
	}
	return true
}

func (v *View) sumRuns(entries []*sample, charts bool, chart *chartBuilder) {
	prior := v.Summary.Seconds
	first := entries[0]
	prev := first.Pipelines[v.Selected]
	for i, s := range entries[1:] {
		before := entries[i]
		if s.gap {
			v.addRun(first, before)
			first = s
			prev = s.Pipelines[v.Selected]
			point := Point{Time: s.At.UnixMilli()}
			v.skip(&point, before.At, s.gapReason(before), "")
			if charts {
				v.Points = append(v.Points, point)
			}
			continue
		}
		// Add seconds in order so jitter rounds exactly as in a replay.
		seconds := s.At.Sub(before.At).Seconds()
		v.Summary.Seconds += seconds
		if !charts {
			continue
		}
		step := s.activity
		if v.Selected != "" {
			now := s.Pipelines[v.Selected]
			step.checkins = now.checkins() - prev.checkins()
			step.completed = now.Completed - prev.Completed
			step.incomplete = now.Incomplete - prev.Incomplete
			step.batches = now.Batch.Count - prev.Batch.Count
			if s.refusals {
				chart.compare(v.Selected, prev, now)
			}
			prev = now
		} else if s.refusals {
			// The order of first appearances is visible in the intake bars.
			for j := range v.Pipelines {
				name := v.Pipelines[j].Name
				chart.compare(name, before.Pipelines[name], s.Pipelines[name])
			}
		}
		chart.draw(v, s.At.UnixMilli(), seconds, step)
	}
	v.addRun(first, entries[len(entries)-1])
	for j := range v.Pipelines {
		row := &v.Pipelines[j]
		if row.Seconds == prior {
			row.Seconds = v.Summary.Seconds
			continue
		}
		// A preceding partial gap left this row with its own duration.
		// Keep the addition order for exact rates under scrape jitter.
		for i, s := range entries[1:] {
			if !s.gap {
				row.Seconds += s.At.Sub(entries[i].At).Seconds()
			}
		}
	}
}

func (c *chartBuilder) compare(name string, prev, now *Pipeline) {
	delta, _ := now.Counters.since(&prev.Counters)
	if delta.refused() != 0 {
		c.observe(name, delta)
	}
}
