package main

import (
	"os"
	"slices"
	"sync"
)

// Each log can contain several attempts under a reused UUID. Only a
// one-to-one match gets a second timestamp, mask and missing list.
type logMatch struct {
	Primary int      `json:"primary"`
	Other   int      `json:"other"`
	At      *int64   `json:"at,omitempty"`
	Mask    string   `json:"mask,omitempty"`
	Missing []string `json:"missing,omitempty"`
}

type comparedReport struct {
	Report
	Match *logMatch `json:"match,omitempty"`
}

func compareReports(primary, other []Report) []comparedReport {
	type key struct{ pipeline, id string }
	counts := make(map[key]*logMatch, len(primary))
	for _, r := range primary {
		k := key{r.Pipeline, r.ID}
		if counts[k] == nil {
			counts[k] = &logMatch{}
		}
		counts[k].Primary++
	}
	for _, r := range other {
		m := counts[key{r.Pipeline, r.ID}]
		if m == nil {
			continue
		}
		m.Other++
		if m.Primary == 1 && m.Other == 1 {
			at := r.At
			m.At, m.Mask, m.Missing = &at, r.Mask, r.Missing
		} else {
			m.At, m.Mask, m.Missing = nil, "", nil
		}
	}
	result := make([]comparedReport, len(primary))
	for i, r := range primary {
		result[i].Report = r
		if m := counts[key{r.Pipeline, r.ID}]; m.Other > 0 {
			result[i].Match = m
		}
	}
	return result
}

// A rotated file can move from one reader to the other between polls.
// Suppress a repeated key from that file, but let new UUIDs from the
// replacement pair normally. The input is a private copy in file order.
func distinctReports(primary, other []Report) []Report {
	var previous *reportFile
	var shared bool
	return slices.DeleteFunc(other, func(r Report) bool {
		if r.source != previous {
			previous = r.source
			shared = r.source != nil && slices.ContainsFunc(primary, func(p Report) bool {
				return p.source != nil && os.SameFile(p.source.info, r.source.info)
			})
		}
		return shared && slices.ContainsFunc(primary, func(p Report) bool {
			return p.ID == r.ID && p.Pipeline == r.Pipeline && p.source != nil &&
				os.SameFile(p.source.info, r.source.info)
		})
	})
}

// Only the collector sees the second file. Browser tabs share immutable
// matches. Rows exclusive to the second log never enter an API response.
type comparison struct {
	reader *ReportLog
	// These fields belong to the collector alone. Reuse the last
	// comparison on quiet polls even when the files have rotated.
	primaryRev, otherRev uint64
	ready, limited       bool
	mu                   sync.RWMutex
	info                 LogInfo
	rows                 []comparedReport
}

func (c *comparison) snapshot() (LogInfo, []comparedReport) {
	c.mu.RLock()
	defer c.mu.RUnlock()
	return c.info, c.rows
}

func (c *comparison) poll(primary *ReportLog) {
	c.reader.poll()
	info := c.reader.infoSnapshot()
	firstInfo := primary.infoSnapshot()
	ready := false
	if info.Problem == "" && firstInfo.Problem == "" && primary.file != nil && c.reader.file != nil {
		// The reader records each file's identity after opening it,
		// including replacements reached through a symlink.
		if os.SameFile(primary.source.info, c.reader.source.info) {
			info.Problem = "Both readers opened the same file. Use logs from two instances."
			// Discard the overlap so it cannot reappear after a rotation.
			c.reader.close()
			c.reader = &ReportLog{path: c.reader.path}
			info.Count = 0
			info.revision = 0
		} else {
			ready = true
		}
	}
	changed := c.ready != ready || c.primaryRev != firstInfo.revision || c.otherRev != info.revision
	var rows []comparedReport
	if changed {
		c.ready, c.primaryRev, c.otherRev = ready, firstInfo.revision, info.revision
		first := primary.recent()
		var other []Report
		if ready {
			other = distinctReports(first, c.reader.recent())
		}
		c.limited = ready && len(other) < info.Count
		rows = compareReports(first, other)
	}
	info.Partial = info.Partial || c.limited
	c.mu.Lock()
	// The browser sees the joined rows. A change on either side or a
	// reader failure can change matches without changing the primary log.
	info.revision = c.info.revision
	if changed {
		c.rows = rows
		info.revision++
	}
	c.info = info
	c.mu.Unlock()
}
