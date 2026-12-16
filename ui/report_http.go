package main

import (
	"crypto/rand"
	"encoding/hex"
	"net/http"
	"strconv"
	"strings"
)

// A tab can keep its visible reports through a refresh. Scope row
// revisions to this handler so restarting the UI cannot reuse old rows.
// Responses remain no-store. A missing header requires a fresh GET.
type reportSession string

func newReportSession() reportSession {
	var id [16]byte
	if _, err := rand.Read(id[:]); err != nil {
		return ""
	}
	return reportSession(hex.EncodeToString(id[:]) + "-")
}

func (s reportSession) mark(w http.ResponseWriter, revision uint64) {
	if s != "" {
		w.Header().Set("Nomarch-Report-Version", string(s)+strconv.FormatUint(revision, 10))
	}
}

func (s reportSession) after(version string) uint64 {
	value, ok := strings.CutPrefix(version, string(s))
	if s == "" || !ok {
		return 0
	}
	n, err := strconv.ParseUint(value, 10, 64)
	if err != nil || value != strconv.FormatUint(n, 10) {
		return 0
	}
	return n
}

func (d *dashboard) reportHandler(session reportSession) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		if d.comparison != nil {
			// A new secondary report can change matches on any older row.
			info, rows := d.comparison.snapshot()
			session.mark(w, info.revision)
			writeJSON(w, http.StatusOK, rows)
			return
		}
		info, rows := d.reports.snapshot(session.after(r.Header.Get("Nomarch-Report-After")))
		if info.Enabled {
			session.mark(w, info.revision)
		}
		if keep := info.Count - len(rows); keep > 0 {
			writeJSON(w, http.StatusOK, struct {
				Keep int      `json:"keep"`
				Rows []Report `json:"rows"`
			}{keep, rows})
			return
		}
		writeJSON(w, http.StatusOK, rows)
	}
}
