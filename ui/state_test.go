package main

import (
	"errors"
	"math"
	"net/http"
	"net/http/httptest"
	"reflect"
	"strings"
	"testing"
	"time"
)

func TestSummaryViewMatchesAllNonChartFields(t *testing.T) {
	now := time.Unix(1700000000, 0)
	d := dashboard{demo: true, history: &History{interval: 5 * time.Second}, reports: &ReportLog{}}
	handler := d.routes()
	check := func(name, filter string) {
		t.Helper()
		path := "/api/state?range=1h" + filter
		full := dashboardJSON[View](t, dashboardRequest(handler, http.MethodGet, path))
		short := dashboardJSON[View](t, dashboardRequest(handler, http.MethodGet, path+"&view=summary"))
		full.Points = []Point{}
		full.BatchBars, full.Intake, full.BarPeriod = nil, nil, 0
		if !reflect.DeepEqual(full, short) {
			t.Fatalf("%s %s mismatch or leftover series, got %d points, %d batch bars, %d intake rows",
				name, filter, len(short.Points), len(short.BatchBars), len(short.Intake))
		}
	}
	check("empty", "")
	d.config = newDemo(now, d.history, d.reports).config
	check("all", "")
	check("selected", "&pipeline=github-checks")
	d.history.record(now.Add(5*time.Second), nil, errors.New("test interruption"))
	check("last good sample", "")
	latest := *d.history.entries[len(d.history.entries)-1].Reading
	latest.At = now.Add(10 * time.Second)
	d.history.record(latest.At, &latest, nil)
	check("after a gap", "")
	check("selected after a gap", "&pipeline=webhook-delivery")
	for path, want := range map[string]int{
		"/api/state?view=summary&pipeline=unknown": http.StatusNotFound,
		"/api/state?view=summary&range=24h":        http.StatusBadRequest,
		"/api/state?view=unsupported":              http.StatusBadRequest,
	} {
		if got := dashboardRequest(handler, http.MethodGet, path).Code; got != want {
			t.Errorf("%s returned %d, want %d", path, got, want)
		}
	}
}

type brokenResponse struct {
	*httptest.ResponseRecorder
	writes, headers int
}

func (w *brokenResponse) WriteHeader(status int) {
	w.headers++
	w.ResponseRecorder.WriteHeader(status)
}

func (w *brokenResponse) Write(p []byte) (int, error) {
	w.writes++
	return 0, errors.New("browser disconnected")
}

func TestJSONEncodingAndWriteFailures(t *testing.T) {
	rec := httptest.NewRecorder()
	writeJSON(rec, http.StatusOK, View{Version: "sensitive", Started: math.NaN()})
	if rec.Code != http.StatusInternalServerError || !strings.HasPrefix(rec.Header().Get("Content-Type"), "text/plain") ||
		strings.Contains(rec.Body.String(), "sensitive") {
		t.Fatalf("invalid JSON must produce a generic 500, got %d %s", rec.Code, rec.Body)
	}
	w := &brokenResponse{ResponseRecorder: httptest.NewRecorder()}
	writeJSON(w, http.StatusTooManyRequests, map[string]string{"error": "retry"})
	if w.headers != 1 || w.writes != 1 || w.Code != http.StatusTooManyRequests {
		t.Fatalf("client disconnected after headers, got %d headers, %d writes, status %d", w.headers, w.writes, w.Code)
	}
}
