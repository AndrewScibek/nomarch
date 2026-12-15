package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func sample(name string) map[string]interface{} {
	return map[string]interface{}{
		"name": name, "seconds": 295, "added": 40, "updated": 5, "completed": 9, "expired": 7,
		"incomplete": 2, "suppressed": 1, "queueFull": 3, "limitRejected": 1, "unavailable": 4,
		"batches": 12, "tracked": 10, "queued": 8, "definition": map[string]string{"value": "private"},
	}
}

func response(selected string) map[string]interface{} {
	return map[string]interface{}{
		"range": 300000, "at": 1700000000123, "interval": 5000, "demo": true, "gaps": 1,
		"selected": selected, "summary": sample(""),
		"pipelines": []map[string]interface{}{sample("alpha"), sample("beta")},
		"grafana":   "private", "log": map[string]bool{"private": true},
	}
}

func invoke(args ...string) (int, string, string) {
	var out, diagnostics bytes.Buffer
	code := run(args, &out, &diagnostics)
	return code, out.String(), diagnostics.String()
}

func TestSingleRequestAndSelection(t *testing.T) {
	const selected = "a+b & /δ\n\033[31m"
	data := response(selected)
	rows := data["pipelines"].([]map[string]interface{})
	rows[0]["name"] = selected
	requests := make(chan string, 3)
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		requests <- r.Method + " " + r.URL.Path
		q := r.URL.Query()
		if len(q) != 3 || q.Get("view") != "summary" || q.Get("range") != "5m" || q.Get("pipeline") != selected {
			t.Errorf("incorrect query: %v", q)
		}
		json.NewEncoder(w).Encode(data)
	}))
	t.Cleanup(server.Close)
	args := []string{"-ui", server.URL + "/proxy/", "-range", "5m", "-pipeline", selected}
	code, text, diag := invoke(args...)
	if code != 0 || diag != "" || !strings.Contains(text, `"a+b & /δ\n\x1b[31m"`) || strings.ContainsAny(text, "\033") ||
		strings.Contains(text, "beta") || !strings.Contains(text, "Nomarch Demo") || !strings.Contains(text, "2023-11-14T22:13:20.123Z") {
		t.Fatalf("bad table %q, %d, %q", text, code, diag)
	}
	code, text, diag = invoke(append(args, "-json")...)
	var obj map[string]interface{}
	if code != 0 || diag != "" || json.Unmarshal([]byte(text), &obj) != nil || strings.Contains(text, "private") ||
		strings.Contains(text, "beta") || obj["selected"] != selected || obj["gaps"] != float64(1) {
		t.Fatalf("bad JSON %q, %d, %q", text, code, diag)
	}
	if got := obj["pipelines"].([]interface{}); len(got) != 1 || got[0].(map[string]interface{})["name"] != selected {
		t.Fatalf("wrong rows %v", got)
	}
	if len(requests) != 2 || <-requests != "GET /proxy/api/state" || <-requests != "GET /proxy/api/state" {
		t.Fatal("expected exactly one summary GET per invocation")
	}
}

func TestCoverageAndAggregate(t *testing.T) {
	data := response("")
	data["demo"] = false
	rows := data["pipelines"].([]map[string]interface{})
	rows[0]["seconds"] = 0
	rows[1]["seconds"] = 300
	rows[1]["added"] = uint64(9007199254740993)
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if _, ok := r.URL.Query()["pipeline"]; ok {
			t.Error("all pipelines must omit the pipeline parameter")
		}
		json.NewEncoder(w).Encode(data)
	}))
	t.Cleanup(server.Close)
	args := []string{"-ui", server.URL, "-range", "5m"}
	code, text, diag := invoke(args...)
	lines := strings.Split(strings.TrimSpace(text), "\n")
	if code != 0 || diag != "" || len(lines) != 5 || !strings.Contains(lines[0], "Live") || !strings.Contains(lines[0], "skipped intervals 1") {
		t.Fatalf("unexpected table %q %q", text, diag)
	}
	for i, want := range []string{
		"All 295.0s 10 8 45 9 2 1 3 1 4",
		`"alpha" 0.0s 10 8 - - - - - - -`,
		`"beta" 300.0s 10 8 9007199254740998 9 2 1 3 1 4`,
	} {
		if got := strings.Join(strings.Fields(lines[i+2]), " "); got != want {
			t.Fatalf("got %s, want %s", got, want)
		}
	}
	code, text, diag = invoke(append(args, "-json")...)
	if code != 0 || diag != "" || !strings.Contains(text, `"incomplete":null`) || !strings.Contains(text, `"added":9007199254740993`) {
		t.Fatalf("missing baseline or loss of precision %s %s", text, diag)
	}
}

func TestRejectUnusableSnapshots(t *testing.T) {
	for name, update := range map[string]func(map[string]interface{}){
		"starting":          func(v map[string]interface{}) { v["at"] = 0 },
		"failed scrape":     func(v map[string]interface{}) { v["problem"] = "private" },
		"no source flag":    func(v map[string]interface{}) { delete(v, "demo") },
		"wrong interval":    func(v map[string]interface{}) { v["interval"] = 0 },
		"wrong range":       func(v map[string]interface{}) { v["range"] = 900000 },
		"wrong selection":   func(v map[string]interface{}) { v["selected"] = "gamma" },
		"negative gaps":     func(v map[string]interface{}) { v["gaps"] = -1 },
		"missing aggregate": func(v map[string]interface{}) { delete(v, "summary") },
		"missing tracked":   func(v map[string]interface{}) { delete(v["summary"].(map[string]interface{}), "tracked") },
		"missing counters":  func(v map[string]interface{}) { delete(v["summary"].(map[string]interface{}), "incomplete") },
		"no matching row":   func(v map[string]interface{}) { v["pipelines"] = []map[string]interface{}{sample("beta")} },
		"duplicate name": func(v map[string]interface{}) {
			v["pipelines"] = []map[string]interface{}{sample("alpha"), sample("alpha")}
		},
		"malformed row": func(v map[string]interface{}) { v["pipelines"].([]map[string]interface{})[0]["seconds"] = -2 },
		"overflow":      func(v map[string]interface{}) { v["summary"].(map[string]interface{})["added"] = ^uint64(0) },
	} {
		t.Run(name, func(t *testing.T) {
			data := response("alpha")
			update(data)
			s := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { json.NewEncoder(w).Encode(data) }))
			t.Cleanup(s.Close)
			code, text, diag := invoke("-ui", s.URL, "-pipeline", "alpha", "-json", "-range", "5m")
			if code != 1 || text != "" || diag == "" || strings.Contains(diag, "private") {
				t.Fatalf("unexpected output %d %q %q", code, text, diag)
			}
		})
	}
}

func TestHTTPFailures(t *testing.T) {
	for name, handler := range map[string]http.HandlerFunc{
		"missing": func(w http.ResponseWriter, r *http.Request) { http.Error(w, "private", 404) },
		"redirect": func(w http.ResponseWriter, r *http.Request) {
			if r.URL.Path != "/api/state" {
				t.Error("followed a redirect")
			}
			http.Redirect(w, r, "/private", 302)
		},
		"server":  func(w http.ResponseWriter, r *http.Request) { http.Error(w, "private", 503) },
		"too big": func(w http.ResponseWriter, r *http.Request) { fmt.Fprint(w, strings.Repeat(" ", maxBytes+1)) },
		"truncated": func(w http.ResponseWriter, r *http.Request) {
			w.Header().Set("Content-Length", "20")
			fmt.Fprint(w, "{}")
		},
		"bad body": func(w http.ResponseWriter, r *http.Request) { fmt.Fprint(w, "private") },
		"timeout":  func(w http.ResponseWriter, r *http.Request) { <-r.Context().Done() },
	} {
		t.Run(name, func(t *testing.T) {
			server := httptest.NewServer(handler)
			t.Cleanup(server.Close)
			args := []string{"-ui", server.URL, "-pipeline", "alpha"}
			if name == "timeout" {
				args = append(args, "-timeout", "20ms")
			}
			code, text, diag := invoke(args...)
			if code != 1 || text != "" || diag == "" || strings.Contains(diag, "private") {
				t.Fatalf("unexpected failure %d %q %q", code, text, diag)
			}
		})
	}
}

func TestCLI(t *testing.T) {
	for _, args := range [][]string{
		{"-unknown"}, {"extra"}, {"-range", "24h"}, {"-timeout", "0"},
		{"-ui", "file:///tmp"}, {"-ui", "https://user:private@localhost"},
		{"-ui", "http://example.invalid/"}, {"-ui", "http://localhost/?private"},
		{"-ui", "http://localhost/#private"}, {"-ui", ":::"},
	} {
		if code, out, diag := invoke(args...); code != 2 || out != "" || diag == "" || strings.Contains(diag, "private") {
			t.Errorf("bad usage %d %q %q", code, out, diag)
		}
	}
	if code, out, diag := invoke("-help"); code != 0 || out != "" || !strings.Contains(diag, "-pipeline") {
		t.Errorf("bad help %d %q %q", code, out, diag)
	}
	for _, url := range []string{"http://127.0.0.1:18082", "http://[::1]:18082", "https://localhost"} {
		for _, window := range []string{"5m", "15m", "1h"} {
			u, err := (options{address: url, window: window, timeout: time.Second}).endpoint()
			if err != nil || !strings.Contains(u, "/api/state?range="+window+"&view=summary") {
				t.Errorf("incorrect endpoint %q %v", u, err)
			}
		}
	}
}

type failedOutput struct{}

func (failedOutput) Write(p []byte) (int, error) { return 0, io.ErrClosedPipe }

func TestOutputError(t *testing.T) {
	s := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { json.NewEncoder(w).Encode(response("")) }))
	t.Cleanup(s.Close)
	for _, flags := range [][]string{{}, {"-json"}} {
		var diag bytes.Buffer
		code := run(append([]string{"-ui", s.URL, "-range", "5m"}, flags...), failedOutput{}, &diag)
		if code != 1 || diag.Len() == 0 {
			t.Fatal("output error ignored")
		}
	}
}

func TestPipelineErrorsAreScoped(t *testing.T) {
	data := response("alpha")
	data["pipelines"].([]map[string]interface{})[1]["updated"] = ^uint64(0)
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/right/api/state":
			if r.URL.Query().Get("pipeline") == "alpha" {
				json.NewEncoder(w).Encode(data)
			} else {
				http.Error(w, `{"error":"Unknown pipeline"}`, http.StatusNotFound)
			}
		default:
			http.NotFound(w, r)
		}
	}))
	t.Cleanup(server.Close)
	for _, tc := range []struct {
		path, pipeline string
		code           int
		message        string
	}{
		{"/right", "alpha", 0, ""},
		{"/right", "absent", 1, "pipeline not found"},
		{"/wrong", "alpha", 1, "HTTP 404"},
	} {
		code, out, diag := invoke("-ui", server.URL+tc.path, "-range", "5m", "-pipeline", tc.pipeline)
		if code != tc.code || !strings.Contains(diag, tc.message) || (code == 0 && !strings.Contains(out, "alpha")) || strings.Contains(out, "beta") {
			t.Errorf("bad result for %v: %d %q %q", tc, code, out, diag)
		}
	}
}
