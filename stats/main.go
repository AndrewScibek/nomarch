// Command nomarch-stats reads one snapshot from the local Nomarch UI.
package main

import (
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"os"
	"strings"
	"time"
)

const maxBytes = 8 << 20

type options struct {
	address, window, pipeline string
	asJSON                    bool
	timeout                   time.Duration
}

func (o options) endpoint() (string, error) {
	u, err := url.Parse(o.address)
	if err != nil || (u.Scheme != "http" && u.Scheme != "https") ||
		u.User != nil || u.RawQuery != "" || u.ForceQuery || u.Fragment != "" {
		return "", errors.New("use a local HTTP or HTTPS dashboard URL without credentials, query or fragment")
	}
	if host := u.Hostname(); !strings.EqualFold(host, "localhost") && !net.ParseIP(host).IsLoopback() {
		return "", errors.New("the Nomarch dashboard listens on loopback")
	}
	if o.timeout <= 0 {
		return "", errors.New("timeout must be positive")
	}
	if o.window != "5m" && o.window != "15m" && o.window != "1h" {
		return "", errors.New("choose a range of 5m, 15m or 1h")
	}
	query := url.Values{"range": {o.window}, "view": {"summary"}}
	if o.pipeline != "" {
		query.Set("pipeline", o.pipeline)
	}
	u.Path = strings.TrimRight(u.Path, "/") + "/api/state"
	u.RawQuery = query.Encode()
	return u.String(), nil
}

func fetch(address string, o options) (*snapshot, error) {
	// Match the dashboard's local-only boundary. Never follow a redirect
	// or send a pipeline name through an HTTP proxy.
	client := http.Client{
		Timeout:       o.timeout,
		Transport:     &http.Transport{DisableKeepAlives: true},
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}
	response, err := client.Get(address)
	if err != nil {
		return nil, errors.New("cannot read the dashboard, check -ui and -timeout")
	}
	defer response.Body.Close()
	if response.StatusCode == http.StatusNotFound && o.pipeline != "" {
		// A missing route at a proxy can also produce a 404.
		var message struct {
			Error string `json:"error"`
		}
		body, readErr := io.ReadAll(io.LimitReader(response.Body, 1024))
		if readErr == nil && json.Unmarshal(body, &message) == nil && message.Error == "Unknown pipeline" {
			return nil, errors.New("pipeline not found, omit -pipeline to list available names")
		}
	}
	if response.StatusCode != http.StatusOK {
		return nil, fmt.Errorf("dashboard returned HTTP %d", response.StatusCode)
	}
	body, err := io.ReadAll(io.LimitReader(response.Body, maxBytes+1))
	if err != nil || len(body) > maxBytes {
		return nil, errors.New("incomplete dashboard response or response larger than 8 MiB")
	}
	var result snapshot
	if err := json.Unmarshal(body, &result); err != nil {
		return nil, errors.New("invalid snapshot, use the dashboard address for -ui")
	}
	if err := result.validate(o); err != nil {
		return nil, err
	}
	return &result, nil
}

func run(args []string, out, diagnostics io.Writer) int {
	var opts options
	flags := flag.NewFlagSet("nomarch-stats", flag.ContinueOnError)
	flags.SetOutput(diagnostics)
	flags.StringVar(&opts.address, "ui", "http://127.0.0.1:18082", "local Nomarch dashboard base URL")
	flags.StringVar(&opts.window, "range", "15m", "observation range (5m, 15m, 1h)")
	flags.StringVar(&opts.pipeline, "pipeline", "", "one exact pipeline name (default all)")
	flags.BoolVar(&opts.asJSON, "json", false, "write the selected counters and gauges as JSON")
	flags.DurationVar(&opts.timeout, "timeout", 5*time.Second, "maximum time to read the dashboard")
	if err := flags.Parse(args); err != nil {
		if errors.Is(err, flag.ErrHelp) {
			return 0
		}
		return 2
	}
	if flags.NArg() != 0 {
		fmt.Fprintln(diagnostics, "nomarch-stats accepts flags only, use -help for options")
		return 2
	}
	address, err := opts.endpoint()
	if err != nil {
		fmt.Fprintln(diagnostics, "nomarch-stats:", err)
		return 2
	}
	result, err := fetch(address, opts)
	if err == nil {
		if opts.asJSON {
			err = json.NewEncoder(out).Encode(result)
		} else {
			err = result.table(out, opts.window)
		}
	}
	if err != nil {
		fmt.Fprintln(diagnostics, "nomarch-stats:", err)
		return 1
	}
	return 0
}

func main() {
	os.Exit(run(os.Args[1:], os.Stdout, os.Stderr))
}
