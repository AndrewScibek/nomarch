package main

import (
	"encoding/json"
	"strings"
	"testing"
	"time"
)

const capacityGaugeLimit = `# TYPE nomarch_tracking_limit_events gauge
nomarch_tracking_limit_events{pipeline="orders \"δ\"\\stage\nB"} 5000
`
const capacityGaugeWindow = `# TYPE nomarch_tracking_window_seconds gauge
nomarch_tracking_window_seconds{pipeline="orders \"δ\"\\stage\nB"} 90
`

func TestTrackingSettingsFromLatestSample(t *testing.T) {
	h := &History{interval: 5 * time.Second}
	local := uint64(7)
	definitions := map[string]*Definition{scrapePipeline: {Name: scrapePipeline, Window: 55, MaxTracked: &local}}
	for i, tc := range []struct {
		extra, limit, window string
	}{
		{"", "", ""},
		{capacityGaugeLimit + capacityGaugeWindow, "5000", "90"},
		{strings.ReplaceAll(capacityGaugeLimit, " 5000", " 0"), "0", ""},
		{capacityGaugeWindow, "", "90"},
		{strings.ReplaceAll(capacityGaugeWindow, " 90", " 18446744073709551616"), "", "18446744073709552000"},
		{"", "", ""},
	} {
		r, err := decodeMetrics([]byte(validScrape + tc.extra))
		if err != nil {
			t.Fatalf("step %d: %v", i, err)
		}
		r.At = time.Unix(1700000000+5*int64(i), 0)
		h.record(r.At, r, nil)
		for _, full := range []bool{false, true} {
			view := h.view(time.Minute, scrapePipeline, definitions, full)
			if view.Gaps != 0 || view.Pipelines[0].Definition.Window != 55 || *view.Pipelines[0].Definition.MaxTracked != local {
				t.Fatalf("file or counter changed at %d", i)
			}
			body, err := json.Marshal(view.Pipelines[0])
			if err != nil {
				t.Fatal(err)
			}
			var values map[string]json.RawMessage
			if err = json.Unmarshal(body, &values); err != nil {
				t.Fatal(err)
			}
			if string(values["trackingLimit"]) != tc.limit || string(values["trackingWindow"]) != tc.window {
				t.Fatalf("wrong limits at step %d: %s", i, body)
			}
		}
	}
}

func TestInvalidTrackingGauges(t *testing.T) {
	for _, bad := range []string{
		strings.Replace(capacityGaugeWindow, " 90", " 0", 1),
		strings.Replace(capacityGaugeWindow, " 90", " +Inf", 1),
		strings.Replace(capacityGaugeLimit, "gauge", "counter", 1),
		strings.Replace(capacityGaugeLimit, " 5000", " -1", 1),
		strings.Replace(capacityGaugeLimit, " 5000", " 2.75", 1),
		strings.Replace(capacityGaugeWindow, " 90", " 1e25", 1),
		capacityGaugeWindow + strings.Split(capacityGaugeWindow, "\n")[1] + "\n",
		strings.Replace(capacityGaugeLimit, "orders", "missing", 1),
	} {
		if _, err := decodeMetrics([]byte(validScrape + bad)); err == nil {
			t.Errorf("accepted invalid gauge %q", bad)
		}
	}
}
