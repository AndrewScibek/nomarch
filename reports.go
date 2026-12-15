package main

import (
	"bytes"
	"encoding/json"
	"errors"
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

// Only public, operational configuration fields are sent to the browser.
// The UI uses an explicit file path and never attempts to discover a config.
type Definition struct {
	Name           string    `json:"name"`
	Window         uint64    `json:"max_seconds_to_reach_end"`
	MaxTracked     *uint64   `json:"max_tracked_events,omitempty"`
	LogCompletions *bool     `json:"log_completions,omitempty"`
	Services       []Service `json:"services"`
}

type Service struct {
	Name     string   `json:"name"`
	Required bool     `json:"required"`
	Children []string `json:"children"`
}

func definitions(path string) (map[string]*Definition, error) {
	if path == "" {
		return nil, nil
	}
	body, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	var c struct {
		Pipelines []*Definition `json:"pipelines"`
	}
	if json.Unmarshal(body, &c) != nil || len(c.Pipelines) == 0 {
		return nil, errors.New("invalid Nomarch config")
	}
	names := map[string]*Definition{}
	for _, p := range c.Pipelines {
		if p == nil || strings.TrimSpace(p.Name) == "" || p.Window == 0 || names[p.Name] != nil || len(p.Services) == 0 || len(p.Services) > 32 || p.MaxTracked != nil && *p.MaxTracked == 0 {
			return nil, errors.New("invalid or duplicate pipeline definition")
		}
		services := map[string]bool{}
		for _, s := range p.Services {
			if strings.TrimSpace(s.Name) == "" || services[s.Name] {
				return nil, errors.New("invalid or duplicate service definition")
			}
			services[s.Name] = true
		}
		for _, s := range p.Services {
			for _, child := range s.Children {
				if !services[child] {
					return nil, errors.New("unknown child service")
				}
			}
		}
		names[p.Name] = p
	}
	return names, nil
}

type Report struct {
	At       int64    `json:"at"`
	ID       string   `json:"id"`
	Pipeline string   `json:"pipeline"`
	Missing  []string `json:"missing"`
	Mask     string   `json:"mask"`
}

type LogInfo struct {
	Enabled bool   `json:"enabled"`
	Problem string `json:"problem,omitempty"`
	Partial bool   `json:"partial"`
	Count   int    `json:"count"`
}

const (
	readLimit  int64 = 2 << 20
	lineLimit        = 32 << 10
	maxReports       = 500
)

// Anchor at both ends. Only the named incomplete-event format is accepted.
// Arbitrary log text, metadata, successful check-ins and paths stay private.
var lossPattern = regexp.MustCompile(`^\[([^ ]+) INFO +nomarch::processor\] event id ([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}) did not complete pipeline ("(?:[^"\\]|\\.)*") : (0b[01]{32}) missing (\[.*\])$`)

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
	parts := lossPattern.FindSubmatch(bytes.TrimSuffix(line, []byte("\r")))
	if len(parts) != 6 {
		return Report{}, false
	}
	at, err := time.Parse(time.RFC3339Nano, string(parts[1]))
	if err != nil {
		return Report{}, false
	}
	r := Report{At: at.UnixMilli(), ID: string(parts[2]), Mask: string(parts[4])}
	if !decodeNames(parts[3], &r.Pipeline) || strings.TrimSpace(r.Pipeline) == "" ||
		!decodeNames(parts[5], &r.Missing) || len(r.Missing) == 0 || len(r.Missing) > 32 {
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
	l.mu.RLock()
	defer l.mu.RUnlock()
	result := append([]Report{}, l.list...)
	slices.Reverse(result)
	return result
}

func (l *ReportLog) add(reports []Report) {
	if len(reports) == 0 {
		return
	}
	l.mu.Lock()
	defer l.mu.Unlock()
	l.list = append(l.list, reports...)
	if len(l.list) > maxReports {
		l.list = slices.Clone(l.list[len(l.list)-maxReports:])
		l.info.Partial = true
	}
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
	l.file, l.offset, l.anchor, l.partial, l.skip = f, 0, nil, nil, false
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
	incoming := make([]byte, size-l.offset)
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
	data := append(l.partial, incoming[:n]...)
	l.partial = nil
	var newReports []Report
	for len(data) > 0 {
		end := bytes.IndexByte(data, '\n')
		if end == -1 {
			if len(data) > lineLimit {
				l.skip = true
				l.status("", true)
			}
			if !l.skip {
				l.partial = bytes.Clone(data)
			}
			break
		}
		line := data[:end]
		data = data[end+1:]
		if l.skip || end > lineLimit {
			l.skip = false
			l.status("", true)
			continue
		}
		if !bytes.Contains(line, []byte(" did not complete pipeline ")) {
			continue
		}
		if report, ok := parseReport(line); ok {
			newReports = append(newReports, report)
		} else {
			l.status("", true)
		}
	}
	l.add(newReports)
	l.status("", false)
}
