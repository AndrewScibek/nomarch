package main

import (
	"bytes"
	"errors"
	"io"
	"net/http"
	"os"
	"regexp"
	"slices"
	"strings"
)

const maxLookupRows = 32

var lookupID = regexp.MustCompile(`^(?:` + uuidPattern + `)$`)
var lookupPrefix = regexp.MustCompile(eventPrefix)
var completionPattern = regexp.MustCompile(eventPrefix + `completed` + pipelineMask + `$`)

type lookupRow struct {
	Report
	Completed bool `json:"completed"`
}

type lookupResult struct {
	Rows    []lookupRow `json:"rows"`
	Limited bool        `json:"limited"`
}

func lookupLine(line []byte) (lookupRow, bool) {
	if parts := completionPattern.FindSubmatch(bytes.TrimSuffix(line, []byte("\r"))); parts != nil {
		r, ok := reportFields(parts)
		return lookupRow{Report: r, Completed: true}, ok
	}
	r, ok := parseReport(line)
	return lookupRow{Report: r}, ok
}

// Work backward over a bounded tail, then return matches in file order.
// Only decode candidate lines. Never match a UUID inside metadata or a
// pipeline name, and never join partial lines from different files.
func readLookup(r io.ReaderAt, size int64, id string) (lookupResult, error) {
	result := lookupResult{Rows: []lookupRow{}}
	if size == 0 {
		return result, nil
	}
	offset := max(int64(0), size-readLimit)
	data := make([]byte, size-offset)
	if _, err := r.ReadAt(data, offset); err != nil {
		return result, err
	}
	if offset > 0 {
		result.Limited = true
		_, data, _ = bytes.Cut(data, []byte{'\n'})
	}
	needle := []byte(" event id " + id + " ")
	end := bytes.LastIndexByte(data, '\n')
	if end != len(data)-1 {
		result.Limited = true
	}
	for end > 0 {
		start := bytes.LastIndexByte(data[:end], '\n') + 1
		line := data[start:end]
		end = start - 1
		if !bytes.Contains(line, needle) {
			continue
		}
		// Text inside another event's name or metadata must not affect
		// even the limited-history flag for the UUID being looked up.
		prefix := lookupPrefix.FindSubmatch(line)
		if prefix == nil || string(prefix[2]) != id {
			continue
		}
		if len(line) > lineLimit {
			result.Limited = true
			continue
		}
		row, ok := lookupLine(line)
		if !ok || row.ID != id {
			result.Limited = true
			continue
		}
		if len(result.Rows) == maxLookupRows {
			result.Limited = true
			break
		}
		result.Rows = append(result.Rows, row)
	}
	slices.Reverse(result.Rows)
	return result, nil
}

// Use the primary reader's existing descriptor. ReadAt does not move
// its cursor. A concurrent rotation may close this descriptor, in which
// case the next lookup can use the replacement after the next poll.
func (l *ReportLog) lookup(id string) (lookupResult, error) {
	l.mu.RLock()
	file, problem := l.file, l.info.Problem
	l.mu.RUnlock()
	if file == nil || problem != "" {
		return lookupResult{}, errors.New("primary log unavailable")
	}
	stat, err := file.Stat()
	if err != nil {
		return lookupResult{}, err
	}
	current, err := os.Stat(l.path)
	if err != nil || !os.SameFile(stat, current) {
		return lookupResult{}, errors.New("primary log changed")
	}
	return readLookup(file, stat.Size(), id)
}

func (d *dashboard) lookupHandler() http.HandlerFunc {
	// Keep the memory cost of a full tail read independent of the number
	// of tabs. The browser only asks when the user submits an exact UUID.
	active := make(chan struct{}, 1)
	return func(w http.ResponseWriter, r *http.Request) {
		ids := r.Header.Values("X-Nomarch-Event")
		if len(ids) != 1 || len(ids[0]) != 36 || r.URL.RawQuery != "" || !lookupID.MatchString(strings.ToLower(ids[0])) {
			writeJSON(w, http.StatusBadRequest, map[string]string{"error": "Supply one UUID in X-Nomarch-Event"})
			return
		}
		id := strings.ToLower(ids[0])
		select {
		case active <- struct{}{}:
			defer func() { <-active }()
		default:
			writeJSON(w, http.StatusTooManyRequests, map[string]string{"error": "Another lookup is running"})
			return
		}
		if d.demo {
			writeJSON(w, http.StatusOK, d.demoLookup(id))
			return
		}
		result, err := d.reports.lookup(id)
		if err != nil {
			writeJSON(w, http.StatusServiceUnavailable, map[string]string{"error": "Primary log unavailable"})
			return
		}
		writeJSON(w, http.StatusOK, result)
	}
}
