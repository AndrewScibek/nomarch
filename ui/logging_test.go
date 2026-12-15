package main

import (
	"encoding/json"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestOptionalLoggingGauges(t *testing.T) {
	const flags = `# TYPE nomarch_completion_logging_enabled gauge
nomarch_completion_logging_enabled{pipeline="orders \"δ\"\\stage\nB"} 1
# TYPE nomarch_metadata_logging_enabled gauge
nomarch_metadata_logging_enabled{pipeline="orders \"δ\"\\stage\nB"} 0
`
	now := time.Unix(1700000000, 0)
	h := &History{interval: 5 * time.Second}
	fileFlag := false
	defs := map[string]*Definition{scrapePipeline: {Name: scrapePipeline, LogCompletions: &fileFlag}}
	for step, extra := range []string{"", flags, strings.Split(flags, "# TYPE nomarch_metadata")[0], ""} {
		reading, err := decodeMetrics([]byte(validScrape + extra))
		if err != nil {
			t.Fatal(err)
		}
		reading.At = now.Add(time.Duration(step) * h.interval)
		h.record(reading.At, reading, nil)
		for _, charts := range []bool{true, false} {
			v := h.view(time.Minute, scrapePipeline, defs, charts)
			row := v.Pipelines[0]
			if (row.CompletionLogging != nil) != (step == 1 || step == 2) || (row.MetadataLogging != nil) != (step == 1) ||
				row.CompletionLogging != nil && !*row.CompletionLogging || row.MetadataLogging != nil && *row.MetadataLogging {
				t.Fatalf("wrong source values at step %d: %+v", step, row)
			}
			if v.Gaps != 0 || row.Definition == nil || *row.Definition.LogCompletions {
				t.Fatal("unexpected gap or config override")
			}
			encoded, err := json.Marshal(row)
			if err != nil || strings.Contains(string(encoded), `"metadataLogging":false`) != (step == 1) {
				t.Fatalf("wrong optional gauge encoding: %v %s", err, encoded)
			}
		}
	}
	for _, bad := range []string{
		strings.Replace(flags, "gauge", "counter", 1), strings.Replace(flags, " 1\n", " 2\n", 1),
		strings.Replace(flags, " 0\n", " NaN\n", 1), strings.Replace(flags, " 0\n", " 0.5\n", 1),
		strings.Replace(flags, "orders", "orphan", 1), flags + strings.Split(flags, "\n")[1] + "\n",
	} {
		if _, err := decodeMetrics([]byte(validScrape + bad)); err == nil {
			t.Errorf("accepted malformed logging settings %q", bad)
		}
	}
}

func TestMetadataOutputFlagInLocalConfig(t *testing.T) {
	path := filepath.Join(t.TempDir(), "config.json")
	for _, value := range []string{`false`, `true`, `"false"`, `null`, `1`, `{}, "log_metadata":true`, `true, "log_metadata":false`} {
		body := strings.Replace(reportTestConfig, `"services":`, `"log_metadata":`+value+`,"services":`, 1)
		writeReportFixture(t, path, body)
		defs, err := definitions(path)
		if value == "false" || value == "true" {
			if err != nil || defs["orders"].LogMetadata == nil || *defs["orders"].LogMetadata != (value == "true") {
				t.Errorf("failed to read log_metadata %q: %v", value, err)
			}
		} else if err == nil {
			t.Errorf("accepted invalid field %q", value)
		}
	}
}
