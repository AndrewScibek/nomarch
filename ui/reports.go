package main

import (
	"bytes"
	"encoding/json"
	"io"
	"os"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"sync"
	"time"
	"unicode/utf8"
)

type Report struct {
	At       int64    `json:"at"`
	ID       string   `json:"id"`
	Pipeline string   `json:"pipeline"`
	Missing  []string `json:"missing"`
	Mask     string   `json:"mask"`
	source   *reportFile
}

// Closed files can still have reports in the retained window. Keep one
// identity per open, without holding on to the file descriptor.
type reportFile struct{ info os.FileInfo }

type LogInfo struct {
	Enabled  bool   `json:"enabled"`
	Lookup   bool   `json:"lookup,omitempty"`
	Problem  string `json:"problem,omitempty"`
	Partial  bool   `json:"partial"`
	Count    int    `json:"count"`
	revision uint64 // version of the visible rows, copied under the same lock
}

const (
	readLimit  int64 = 2 << 20
	lineLimit        = 32 << 10
	maxReports       = 500
)

// Anchor at both ends. The regular report list accepts only losses, even
// when separate, on-demand completion lookup is enabled.
const uuidPattern = `[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}`
const eventPrefix = `^\[([^ ]+) INFO +nomarch::processor\] event id (` + uuidPattern + `) `
const pipelineMask = ` pipeline ("(?:[^"\\]|\\.)*") : (0b[01]{32})`

var lossPattern = regexp.MustCompile(eventPrefix + `did not complete` + pipelineMask + ` missing (\[.*\])$`)

// Most Rust Debug strings are valid JSON. Translate the two additional
// escapes Rust uses for non-printing characters, leaving \\ untouched.
func decodeNames(raw []byte, dest any) bool {
	if json.Unmarshal(raw, dest) == nil {
		return true
	}
	normalized := make([]byte, 0, len(raw))
	for i := 0; i < len(raw); i++ {
		if raw[i] != '\\' || i+1 == len(raw) {
			normalized = append(normalized, raw[i])
			continue
		}
		i++
		switch {
		case raw[i] == '0':
			normalized = append(normalized, `\u0000`...)
		case raw[i] == 'u' && i+1 < len(raw) && raw[i+1] == '{':
			digits, _, found := bytes.Cut(raw[i+2:], []byte{'}'})
			if !found || len(digits) > 6 {
				return false
			}
			n, err := strconv.ParseUint(string(digits), 16, 32)
			if err != nil || !utf8.ValidRune(rune(n)) {
				return false
			}
			quoted, _ := json.Marshal(string(rune(n)))
			normalized = append(normalized, quoted[1:len(quoted)-1]...)
			i += 2 + len(digits)
		default:
			normalized = append(normalized, '\\', raw[i])
		}
	}
	return json.Unmarshal(normalized, dest) == nil
}

func parseReport(line []byte) (Report, bool) {
	return reportFields(lossPattern.FindSubmatch(bytes.TrimSuffix(line, []byte("\r"))))
}

// Decode both names into one Report. Passing their addresses to the
// JSON decoder makes the containing value escape to the heap.
func reportFields(parts [][]byte) (Report, bool) {
	if parts == nil {
		return Report{}, false
	}
	at, err := time.Parse(time.RFC3339Nano, string(parts[1]))
	if err != nil {
		return Report{}, false
	}
	r := Report{At: at.UnixMilli(), ID: string(parts[2]), Mask: string(parts[4])}
	if !decodeNames(parts[3], &r.Pipeline) || strings.TrimSpace(r.Pipeline) == "" {
		return Report{}, false
	}
	if len(parts) == 5 { // A completion has no missing-service list.
		return r, true
	}
	if !decodeNames(parts[5], &r.Missing) || len(r.Missing) == 0 || len(r.Missing) > 32 {
		return Report{}, false
	}
	for i, name := range r.Missing {
		if strings.TrimSpace(name) == "" || slices.Contains(r.Missing[:i], name) {
			return Report{}, false
		}
	}
	return r, true
}

// Poll a local file in bounded reads. Keep a partial final line until the
// writer finishes it. Rotation or truncation starts a fresh cursor.
type ReportLog struct {
	mu      sync.RWMutex
	info    LogInfo
	list    []Report
	file    *os.File
	source  *reportFile
	anchor  []byte
	offset  int64
	partial []byte
	skip    bool
	path    string
}

func (l *ReportLog) infoSnapshot() LogInfo {
	l.mu.RLock()
	defer l.mu.RUnlock()
	return l.info
}

func (l *ReportLog) recent() []Report {
	_, rows := l.snapshot(0)
	return rows
}

// Single-log rows are immutable. Every append advances the revision by
// the number of rows inserted, even once the list is full. Send only the
// new tail when the caller still has the rest. Zero requests a full list.
func (l *ReportLog) snapshot(after uint64) (LogInfo, []Report) {
	l.mu.RLock()
	info := l.info
	rows := l.list
	if after > 0 && after < info.revision {
		if added := info.revision - after; added < uint64(len(rows)) {
			rows = rows[len(rows)-int(added):]
		}
	}
	result := append([]Report{}, rows...)
	l.mu.RUnlock()
	slices.Reverse(result)
	return info, result
}

func (l *ReportLog) add(reports []Report) {
	if len(reports) == 0 {
		return
	}
	l.mu.Lock()
	defer l.mu.Unlock()
	if len(reports) > maxReports {
		reports = reports[len(reports)-maxReports:]
		l.info.Partial = true
	}
	// Readers get their own slice in recent(). Discard the oldest rows
	// before appending so a full list can reuse its backing array.
	if keep := maxReports - len(reports); keep < len(l.list) {
		l.list = slices.Delete(l.list, 0, len(l.list)-keep)
		l.info.Partial = true
	}
	l.list = append(l.list, reports...)
	l.info.revision += uint64(len(reports))
	l.info.Count = len(l.list)
}

func (l *ReportLog) status(message string, partial bool) {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.info.Enabled = true
	l.info.Problem = message
	l.info.Partial = l.info.Partial || partial
}

func (l *ReportLog) close() {
	l.mu.Lock()
	defer l.mu.Unlock()
	if l.file != nil {
		l.file.Close()
		l.file = nil
	}
}

func (l *ReportLog) poll() {
	if l.path == "" {
		return
	}
	// Finish the old file before following a rename. Keep its descriptor
	// through the gap between the rename and creation of the replacement.
	var old os.FileInfo
	if l.file != nil {
		var err error
		old, err = l.file.Stat()
		if err == nil {
			l.readTo(old.Size())
		} else {
			l.status("Cannot stat the previous report file.", true)
			l.close()
		}
	}
	stat, err := os.Stat(l.path)
	if err != nil || !stat.Mode().IsRegular() {
		l.status("Cannot read the configured report file.", false)
		return
	}
	if old != nil && os.SameFile(old, stat) {
		return
	}
	f, err := os.Open(l.path)
	if err != nil {
		l.status("Cannot open the configured report file.", false)
		return
	}
	stat, err = f.Stat()
	if err != nil || !stat.Mode().IsRegular() {
		f.Close()
		l.status("Invalid report file.", false)
		return
	}
	if l.file != nil {
		l.status("", len(l.partial) != 0)
		l.close()
	}
	l.mu.Lock()
	l.file = f
	l.mu.Unlock()
	l.offset, l.anchor, l.partial, l.skip = 0, nil, nil, false
	l.source = &reportFile{stat}
	l.readTo(stat.Size())
}

// A copytruncate rotation can regrow past the previous offset between
// polls. Check the last bytes we actually consumed before resuming.
func (l *ReportLog) sameTail() bool {
	if len(l.anchor) == 0 {
		return true
	}
	var b [256]byte
	last := b[:len(l.anchor)]
	_, err := l.file.ReadAt(last, l.offset-int64(len(last)))
	return err == nil && bytes.Equal(last, l.anchor)
}

func (l *ReportLog) readTo(size int64) {
	if size < l.offset || !l.sameTail() {
		l.offset = 0
		l.partial = nil
		l.anchor = nil
		l.skip = false
		l.status("", true)
	}
	if size-l.offset > readLimit {
		l.offset = size - readLimit
		l.anchor = nil
		l.partial = nil
		l.skip = true
		l.status("", true)
	}
	if size == l.offset {
		l.status("", false)
		return
	}
	// Leave room for a line split across two polls and read the rest in
	// place. Only a short unfinished tail survives the current read.
	prefix := len(l.partial)
	data := make([]byte, prefix+int(size-l.offset))
	copy(data, l.partial)
	incoming := data[prefix:]
	n, err := l.file.ReadAt(incoming, l.offset)
	if err != nil && err != io.EOF {
		l.status("Cannot read new report lines.", false)
		return
	}
	l.offset += int64(n)
	if n >= 256 {
		l.anchor = append(l.anchor[:0], incoming[n-256:n]...)
	} else {
		l.anchor = append(l.anchor, incoming[:n]...)
		l.anchor = l.anchor[max(0, len(l.anchor)-256):]
	}
	data = data[:prefix+n]
	l.partial = nil

	// Locate candidate lines by byte offset. Every read is bounded by
	// readLimit plus one unfinished line, so uint32 offsets suffice.
	limited := false
	positions := make([]uint32, 0, 32)
	for start := 0; start < len(data); {
		size := bytes.IndexByte(data[start:], '\n')
		if size < 0 {
			if len(data)-start > lineLimit {
				l.skip = true
				limited = true
			}
			if !l.skip {
				l.partial = bytes.Clone(data[start:])
			}
			break
		}
		if l.skip || size > lineLimit {
			l.skip = false
			limited = true
		} else if bytes.Contains(data[start:start+size], []byte(" did not complete pipeline ")) {
			positions = append(positions, uint32(start))
		}
		start += size + 1
	}

	// Decode newest first. A malformed line marks history incomplete
	// without displacing an older valid report.
	newReports := make([]Report, 0, min(len(positions), maxReports))
	for i := len(positions) - 1; i >= 0; i-- {
		if len(newReports) == maxReports {
			limited = true
			break
		}
		line, _, _ := bytes.Cut(data[positions[i]:], []byte{'\n'})
		if report, ok := parseReport(line); ok {
			report.source = l.source
			newReports = append(newReports, report)
		} else {
			limited = true
		}
	}
	slices.Reverse(newReports)
	l.add(newReports)
	l.status("", limited)
}
