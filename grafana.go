package main

import (
	"errors"
	"net/url"
	"path"
	"strconv"
	"strings"
)

// Grafana is an optional navigation target. The collector never contacts it.
// Only fixed dashboard selectors survive a URL pasted from a browser.
func parseGrafana(raw string) (*url.URL, error) {
	if raw == "" {
		return nil, nil
	}
	invalid := errors.New("provide an http(s) Grafana dashboard URL with /d/<uid>, without credentials or a fragment")
	u, err := url.Parse(raw)
	if err != nil || (u.Scheme != "https" && u.Scheme != "http") || u.Hostname() == "" ||
		u.User != nil || u.Fragment != "" || strings.ContainsAny(u.Path, "\\\r\n\t") {
		return nil, invalid
	}
	// Match the browser's effective destination. Parse has already decoded
	// escaped dot segments, which would otherwise navigate out of /d/.
	if path.Clean(u.Path) != strings.TrimSuffix(u.Path, "/") ||
		strings.Contains(strings.ToLower(u.EscapedPath()), "%2f") {
		return nil, invalid
	}
	if port := u.Port(); port != "" {
		if value, err := strconv.ParseUint(port, 10, 16); err != nil || value == 0 {
			return nil, invalid
		}
	}
	_, dashboard, ok := strings.Cut(u.Path, "/d/")
	if !ok || dashboard == "" || strings.HasPrefix(dashboard, "/") {
		return nil, invalid
	}
	params, err := url.ParseQuery(u.RawQuery)
	if err != nil {
		return nil, invalid
	}
	fixed := url.Values{}
	for _, key := range []string{"orgId", "var-job", "var-instance"} {
		if value := params.Get(key); value != "" {
			fixed.Set(key, value)
		}
	}
	u.RawQuery = fixed.Encode()
	return u, nil
}

// Anchor the dashboard to the last good sample. Pausing the tab or losing
// the upstream must not silently shift a historical investigation to now.
func grafanaLink(target *url.URL, view *View) string {
	if target == nil || view.Demo || view.At == 0 {
		return ""
	}
	link := *target
	pipeline := view.Selected
	if pipeline == "" {
		pipeline = "$__all"
	}
	q := link.Query()
	q.Set("var-pipeline", pipeline)
	q.Set("from", strconv.FormatInt(view.At-view.Range, 10))
	q.Set("to", strconv.FormatInt(view.At, 10))
	link.RawQuery = q.Encode()
	return link.String()
}
