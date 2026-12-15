package main

import (
	"errors"
	"fmt"
	"io"
	"strconv"
	"text/tabwriter"
	"time"
)

// Only decode the fields this command publishes. In particular, configuration
// details and Grafana URLs in the upstream response stay out of CI output.
type snapshot struct {
	Demo      *bool  `json:"demo"`
	At        int64  `json:"at"`
	Interval  int64  `json:"interval"`
	Range     int64  `json:"range"`
	Selected  string `json:"selected"`
	Gaps      *int   `json:"gaps"`
	Summary   stats  `json:"summary"`
	Pipelines []row  `json:"pipelines"`
	Problem   string `json:"problem,omitempty"`
}

type row struct {
	Name string `json:"name"`
	stats
}

type stats struct {
	Seconds *float64 `json:"seconds"`
	Tracked *uint64  `json:"tracked"`
	Queued  *uint64  `json:"queued"`
	activity
}

// Missing fields must never turn into zero losses or zero refusals. For
// a baseline with no valid interval, only the two live gauges are known.
type activity struct {
	Added         *uint64 `json:"added"`
	Updated       *uint64 `json:"updated"`
	Completed     *uint64 `json:"completed"`
	Expired       *uint64 `json:"expired"`
	Incomplete    *uint64 `json:"incomplete"`
	Suppressed    *uint64 `json:"suppressed"`
	QueueFull     *uint64 `json:"queueFull"`
	LimitRejected *uint64 `json:"limitRejected"`
	Unavailable   *uint64 `json:"unavailable"`
	Batches       *uint64 `json:"batches"`
}

func (s *stats) valid() bool {
	if s.Seconds == nil || *s.Seconds < 0 || s.Tracked == nil || s.Queued == nil {
		return false
	}
	if *s.Seconds == 0 {
		s.activity = activity{}
		return true
	}
	return s.Added != nil && s.Updated != nil && *s.Added <= ^uint64(0)-*s.Updated &&
		s.Completed != nil && s.Expired != nil && s.Incomplete != nil &&
		s.Suppressed != nil && s.QueueFull != nil && s.LimitRejected != nil &&
		s.Unavailable != nil && s.Batches != nil
}

func (v *snapshot) validate(o options) error {
	if v.Problem != "" {
		return errors.New("the latest collection failed, check Connection in the dashboard")
	}
	if v.At == 0 {
		return errors.New("waiting for a successful Nomarch sample")
	}
	window, _ := time.ParseDuration(o.window)
	if v.At < 0 || v.Demo == nil || v.Range != window.Milliseconds() || v.Selected != o.pipeline ||
		v.Interval <= 0 || v.Gaps == nil || *v.Gaps < 0 || !v.Summary.valid() {
		return errors.New("unexpected dashboard range, selection or counters")
	}
	// The UI returns every row even for a selected pipeline. Keep its
	// own selection-aware summary. Other rows can cover different times.
	seen := make(map[string]bool, len(v.Pipelines))
	filtered := v.Pipelines[:0]
	for _, p := range v.Pipelines {
		if p.Name == "" || seen[p.Name] {
			return errors.New("missing or duplicate pipeline name")
		}
		seen[p.Name] = true
		if o.pipeline != "" && p.Name != o.pipeline {
			continue
		}
		if !p.valid() {
			return errors.New("invalid counters in dashboard row")
		}
		filtered = append(filtered, p)
	}
	if len(filtered) == 0 {
		return errors.New("no matching pipeline in the current snapshot")
	}
	v.Pipelines = filtered
	return nil
}

func (s stats) writeRow(w io.Writer, name string) {
	fmt.Fprintf(w, "%s\t%.1fs\t%d\t%d\t", name, *s.Seconds, *s.Tracked, *s.Queued)
	if *s.Seconds == 0 {
		fmt.Fprintln(w, "-\t-\t-\t-\t-\t-\t-")
		return
	}
	fmt.Fprintf(w, "%d\t%d\t%d\t%d\t%d\t%d\t%d\n", *s.Added+*s.Updated, *s.Completed,
		*s.Incomplete, *s.Suppressed, *s.QueueFull, *s.LimitRejected, *s.Unavailable)
}

func (v *snapshot) table(out io.Writer, window string) error {
	mode := "Live"
	if *v.Demo {
		mode = "Demo"
	}
	at := time.Unix(v.At/1000, v.At%1000*int64(time.Millisecond)).UTC()
	if _, err := fmt.Fprintf(out, "Nomarch %s   %s   %s   skipped intervals %d\n",
		mode, at.Format(time.RFC3339Nano), window, *v.Gaps); err != nil {
		return err
	}
	w := tabwriter.NewWriter(out, 0, 0, 2, ' ', 0)
	fmt.Fprintln(w, "Pipeline\tObserved\tTracked\tQueued\tCheck-ins\tDone\tIncomplete\tSuppressed\tFull\tLimit\tUnavailable")
	if v.Selected == "" {
		v.Summary.writeRow(w, "All")
	}
	for _, p := range v.Pipelines {
		// Quote control characters even when names come from trusted config.
		p.writeRow(w, strconv.Quote(p.Name))
	}
	return w.Flush()
}
