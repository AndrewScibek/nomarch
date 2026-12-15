package main

import (
	"context"
	"crypto/rand"
	"embed"
	"encoding/hex"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io/fs"
	"log"
	"net"
	"net/http"
	"net/url"
	"os"
	"os/signal"
	"strconv"
	"strings"
	"syscall"
	"time"
)

//go:embed web
var assets embed.FS

type dashboard struct {
	history    *History
	reports    *ReportLog
	comparison *comparison
	config     map[string]*Definition
	demo       bool
	lookup     bool
	grafana    *url.URL
}

func (d *dashboard) collect(ctx context.Context, source Source) {
	defer d.reports.close()
	if d.comparison != nil {
		defer func() { d.comparison.reader.close() }()
	}
	interval := d.history.interval
	tick := time.NewTicker(interval)
	defer tick.Stop()
	collect := func() {
		at := time.Now()
		scrape, cancel := context.WithTimeout(ctx, min(interval, 5*time.Second))
		value, err := source.Read(scrape, at)
		cancel()
		if ctx.Err() == nil {
			d.history.record(at, value, err)
			d.reports.poll()
			if d.comparison != nil {
				d.comparison.poll(d.reports)
			}
		}
	}
	// Demo history already includes the current sample.
	if !d.demo {
		collect()
	}
	for {
		select {
		case <-ctx.Done():
			return
		case <-tick.C:
			collect()
		}
	}
}

// Commit the status only when the encoder has a valid document. This
// avoids copying its buffer into a second slice for each refresh.
type jsonResponse struct {
	dst    http.ResponseWriter
	status int
}

func (out *jsonResponse) Write(p []byte) (int, error) {
	if out.status != 0 {
		out.dst.Header().Set("Content-Type", "application/json; charset=utf-8")
		out.dst.WriteHeader(out.status)
		out.status = 0
	}
	return out.dst.Write(p)
}

func writeJSON(w http.ResponseWriter, status int, data any) {
	out := jsonResponse{dst: w, status: status}
	if err := json.NewEncoder(&out).Encode(data); err != nil && out.status != 0 {
		http.Error(w, "Cannot encode dashboard response", http.StatusInternalServerError)
	}
}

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

func (d *dashboard) state(w http.ResponseWriter, r *http.Request, session reportSession) {
	query := r.URL.Query()
	var window time.Duration
	switch query.Get("range") {
	case "5m":
		window = 5 * time.Minute
	case "", "15m":
		window = 15 * time.Minute
	case "1h":
		window = time.Hour
	default:
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": "Choose 5m, 15m or 1h"})
		return
	}
	view := query.Get("view")
	selected := query.Get("pipeline")
	timings := query.Get("timings")
	if timings != "" && timings != "0" && timings != "1" {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": "Choose timings=0 or timings=1"})
		return
	}
	var v View
	switch view {
	case "", "full", "summary":
		var entries []*sample
		v, entries = d.history.snapshot(window, selected, d.config, view != "summary")
		if timings == "1" && v.Summary.Seconds > 0 && len(v.Summary.hist) != 0 {
			// All pipelines in a reading have the same validated bounds.
			// Use the exact intervals and pooled counts behind the selected p95.
			latest := entries[len(entries)-1]
			bounds := latest.Pipelines[v.Pipelines[0].Name].Batch.Bounds
			v.Timings = &BatchTimings{UpperSeconds: bounds, AtMost: v.Summary.hist}
		}
	case "process":
		if timings == "1" {
			writeJSON(w, http.StatusBadRequest, map[string]string{"error": "Batch timings require full or summary view"})
			return
		}
		if selected != "" {
			writeJSON(w, http.StatusBadRequest, map[string]string{"error": "Process history covers all pipelines"})
			return
		}
		var entries []*sample
		v, entries = d.history.snapshot(window, "", d.config, false)
		v.addProcess(entries)
	default:
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": "Choose full, summary or process"})
		return
	}
	if len(v.Pipelines) != 0 && v.Selected != selected {
		writeJSON(w, http.StatusNotFound, map[string]string{"error": "Unknown pipeline"})
		return
	}
	v.Demo = d.demo
	v.Grafana = grafanaLink(d.grafana, &v)
	v.Log = d.reports.infoSnapshot()
	v.Log.Lookup = d.lookup
	revision := v.Log.revision
	if d.comparison != nil {
		info, _ := d.comparison.snapshot()
		v.Comparison = &info
		revision = info.revision
	}
	if v.Log.Enabled {
		session.mark(w, revision)
	}
	writeJSON(w, http.StatusOK, v)
}

func (d *dashboard) routes() http.Handler {
	mux := http.NewServeMux()
	session := newReportSession()
	mux.HandleFunc("GET /api/state", func(w http.ResponseWriter, r *http.Request) {
		d.state(w, r, session)
	})
	if d.lookup {
		mux.HandleFunc("GET /api/lookup", d.lookupHandler())
	}
	mux.HandleFunc("GET /api/reports", func(w http.ResponseWriter, _ *http.Request) {
		if d.comparison != nil {
			info, rows := d.comparison.snapshot()
			session.mark(w, info.revision)
			writeJSON(w, http.StatusOK, rows)
			return
		}
		info, rows := d.reports.snapshot()
		if info.Enabled {
			session.mark(w, info.revision)
		}
		writeJSON(w, http.StatusOK, rows)
	})
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, _ *http.Request) {
		writeJSON(w, http.StatusOK, map[string]string{"status": "up"})
	})
	web, err := fs.Sub(assets, "web")
	if err != nil {
		panic(err)
	}
	static := http.FileServerFS(web)
	mux.Handle("GET /{$}", static)
	for _, path := range []string{"/app.js", "/chart.js", "/lookup.js", "/map.js", "/timings.js", "/styles.css", "/favicon.svg"} {
		mux.Handle("GET "+path, static)
	}
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Cache-Control", "no-store")
		w.Header().Set("X-Content-Type-Options", "nosniff")
		w.Header().Set("Referrer-Policy", "no-referrer")
		w.Header().Set("Content-Security-Policy", "default-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'; object-src 'none'")
		w.Header().Set("Cross-Origin-Resource-Policy", "same-origin")
		// The UI has no authentication. Reject non-loopback Host headers
		// and don't make a local report log available to other sites.
		host := r.Host
		if h, _, err := net.SplitHostPort(host); err == nil {
			host = h
		}
		if !loopback(host) || r.Header.Get("Sec-Fetch-Site") == "cross-site" && strings.HasPrefix(r.URL.Path, "/api/") {
			http.Error(w, "Use the local dashboard address", http.StatusForbidden)
			return
		}
		mux.ServeHTTP(w, r)
	})
}

func loopback(host string) bool {
	return strings.EqualFold(host, "localhost") || net.ParseIP(strings.Trim(host, "[]")).IsLoopback()
}

type options struct {
	listen, address, config, reports, compareReports, grafana string
	interval                                                  time.Duration
	demo, lookup                                              bool
}

func run(ctx context.Context, opts options) error {
	if opts.interval < 2*time.Second || opts.interval > time.Minute {
		return errors.New("choose a sample interval between 2s and 1m")
	}
	host, _, err := net.SplitHostPort(opts.listen)
	if err != nil || !loopback(host) {
		return errors.New("choose a loopback address and port for -listen")
	}
	if opts.lookup && opts.reports == "" && !opts.demo {
		return errors.New("use -lookup with a primary -reports file")
	}
	d := &dashboard{history: &History{interval: opts.interval}, reports: &ReportLog{path: opts.reports}, demo: opts.demo, lookup: opts.lookup || opts.demo}
	var source Source
	if opts.demo {
		if opts.config != "" || opts.reports != "" || opts.compareReports != "" || opts.address != "" || opts.grafana != "" {
			return errors.New("use -demo on its own without a live source, config, report file or Grafana dashboard")
		}
		demo := newDemo(time.Now(), d.history, d.reports)
		d.config = demo.config
		source = demo
	} else {
		if opts.compareReports != "" {
			if opts.reports == "" || opts.reports == opts.compareReports {
				return errors.New("use -compare-reports with a different -reports file")
			}
			d.comparison = &comparison{reader: &ReportLog{path: opts.compareReports}, rows: []comparedReport{}}
		}
		if opts.address == "" {
			opts.address = os.Getenv("NOMARCH_URL")
		}
		if opts.address == "" {
			return errors.New("provide -nomarch or NOMARCH_URL to read a live instance, or -demo for simulated data")
		}
		source, err = NewLive(opts.address, min(opts.interval, 5*time.Second))
		if err != nil {
			return err
		}
		d.grafana, err = parseGrafana(opts.grafana)
		if err != nil {
			return err
		}
		d.config, err = definitions(opts.config)
		if err != nil {
			return fmt.Errorf("configuration: %w", err)
		}
	}
	listener, err := net.Listen("tcp", opts.listen)
	if err != nil {
		return err
	}
	defer listener.Close()
	if !listener.Addr().(*net.TCPAddr).IP.IsLoopback() {
		return errors.New("listener must resolve to loopback")
	}
	server := &http.Server{
		Handler: d.routes(), ReadHeaderTimeout: 5 * time.Second, ReadTimeout: 10 * time.Second,
		WriteTimeout: 15 * time.Second, IdleTimeout: time.Minute, MaxHeaderBytes: 32 << 10,
	}
	ctx, cancel := context.WithCancel(ctx)
	collected := make(chan struct{})
	go func() {
		defer close(collected)
		d.collect(ctx, source)
	}()
	defer func() { cancel(); <-collected }()
	log.Printf("Nomarch UI listening on http://%s (demo=%t)", listener.Addr(), opts.demo)
	exit := make(chan error, 1)
	go func() { exit <- server.Serve(listener) }()
	select {
	case err := <-exit:
		return err
	case <-ctx.Done():
		shutdown, stop := context.WithTimeout(context.Background(), 5*time.Second)
		defer stop()
		defer server.Close()
		return server.Shutdown(shutdown)
	}
}

func main() {
	var opts options
	flag.StringVar(&opts.listen, "listen", "127.0.0.1:18082", "local HTTP listener")
	flag.StringVar(&opts.address, "nomarch", "", "Nomarch base URL (defaults to NOMARCH_URL)")
	flag.StringVar(&opts.config, "config", "", "optional local Nomarch config.json for service names and limits")
	flag.StringVar(&opts.reports, "reports", "", "optional local text file containing Nomarch stdout")
	flag.StringVar(&opts.compareReports, "compare-reports", "", "optional stdout log from a second instance to match against -reports")
	flag.BoolVar(&opts.lookup, "lookup", false, "let local users look up a UUID in recent completion and loss lines from -reports")
	flag.StringVar(&opts.grafana, "grafana", "", "optional Grafana dashboard URL to open in the browser")
	flag.DurationVar(&opts.interval, "interval", 5*time.Second, "time between scrapes, from 2s through 1m")
	flag.BoolVar(&opts.demo, "demo", false, "show generated sample traffic without connecting to Nomarch")
	flag.Parse()
	if flag.NArg() > 0 {
		log.Fatal("unexpected argument, see -help for usage")
	}
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	if err := run(ctx, opts); err != nil {
		log.Fatal(err)
	}
}
