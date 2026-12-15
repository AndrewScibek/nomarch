package main

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
	"time"
)

const reportTimestamp = "2026-12-15T13:29:26Z"

func reportID(n int) string { return fmt.Sprintf("00000000-0000-0000-0000-%012x", n) }

func lossLine(n int) string {
	// Captured from a local Nomarch with synthetic pipeline and service names.
	return fmt.Sprintf(`[%s INFO  nomarch::processor] event id %s did not complete pipeline "orders \"δ\"\\stage\nB" : 0b00000000000000000000000000000001 missing ["review \"δ\"\\pack\nB"]`, reportTimestamp, reportID(n))
}

const metadataLine = `[2026-12-15T13:29:26Z INFO  nomarch::processor] event ids [00000000-0000-0000-0000-000000000001] meta {"fixture": ["synthetic-report-probe"]}`

func TestParseReportDecodesNomarchLosses(t *testing.T) {
	got, ok := parseReport([]byte(lossLine(1) + "\r"))
	want := Report{
		At: time.Date(2026, 12, 15, 13, 29, 26, 0, time.UTC).UnixMilli(),
		ID: reportID(1), Pipeline: "orders \"δ\"\\stage\nB",
		Missing: []string{"review \"δ\"\\pack\nB"}, Mask: "0b00000000000000000000000000000001",
	}
	if !ok || !reflect.DeepEqual(got, want) {
		t.Fatalf("parseReport() = %+v, %t; want %+v", got, ok, want)
	}
}

func TestParseReportDecodesRustDebugControlsAndLiteralBackslashes(t *testing.T) {
	line := fmt.Sprintf(`[%s INFO  nomarch::processor] event id %s did not complete pipeline "controls\0east\u{200b} \\0 \\u{7}" : 0b00000000000000000000000000000001 missing ["verify\u{7}item", "literal\\u{7}", "literal\\0"]`, reportTimestamp, reportID(3))
	got, ok := parseReport([]byte(line))
	wantPipeline := "controls\x00east\u200b \\0 \\u{7}"
	wantMissing := []string{"verify\x07item", `literal\u{7}`, `literal\0`}
	if !ok || got.Pipeline != wantPipeline || !reflect.DeepEqual(got.Missing, wantMissing) {
		t.Fatalf("parseReport() read pipeline %q, missing %q, ok %t; want pipeline %q, missing %q",
			got.Pipeline, got.Missing, ok, wantPipeline, wantMissing)
	}
}

func TestParseReportRejectsMalformedAndUnrelatedLines(t *testing.T) {
	valid := lossLine(1)
	prefix, _, _ := strings.Cut(valid, " missing ")
	for name, line := range map[string]string{
		"metadata":           metadataLine,
		"embedded loss":      metadataLine + " " + valid,
		"trailing metadata":  valid + " " + metadataLine,
		"completed":          strings.Replace(prefix, "did not complete", "completed", 1),
		"wrong logger":       strings.Replace(valid, "nomarch::processor", "nomarch::other", 1),
		"invalid timestamp":  strings.Replace(valid, reportTimestamp, "2026-99-15T13:29:26Z", 1),
		"short mask":         strings.Replace(valid, "0b00000000", "0b", 1),
		"malformed missing":  strings.Replace(valid, " missing [", " missing [[", 1),
		"empty missing list": prefix + " missing []",
		"null missing name":  prefix + ` missing ["valid", null]`,
		"empty missing name": prefix + ` missing [""]`,
		"blank missing name": prefix + ` missing [" \t"]`,
	} {
		t.Run(name, func(t *testing.T) {
			if got, ok := parseReport([]byte(line)); ok {
				t.Errorf("parseReport exposed non-report input as %+v", got)
			}
		})
	}
}

func writeReportFixture(t *testing.T, path, content string) {
	t.Helper()
	if err := os.WriteFile(path, []byte(content), 0o600); err != nil {
		t.Fatal(err)
	}
}

func appendReportFixture(t *testing.T, path, content string) {
	t.Helper()
	f, err := os.OpenFile(path, os.O_WRONLY|os.O_APPEND, 0)
	if err != nil {
		t.Fatal(err)
	}
	_, writeErr := f.WriteString(content)
	closeErr := f.Close()
	if writeErr != nil {
		t.Fatal(writeErr)
	}
	if closeErr != nil {
		t.Fatal(closeErr)
	}
}

func checkRecentReports(t *testing.T, log *ReportLog, newest ...int) {
	t.Helper()
	log.poll()
	info, list := log.infoSnapshot(), log.recent()
	if !info.Enabled || info.Problem != "" || info.Count != len(newest) || len(list) != len(newest) {
		t.Fatalf("poll status %+v, got %d reports, want %d", info, len(list), len(newest))
	}
	for i, id := range newest {
		if list[i].ID != reportID(id) {
			t.Errorf("report %d id = %s, want %s", i, list[i].ID, reportID(id))
		}
	}
}

func TestReportLogContinuesAfterMissingPartialRotatedAndTruncatedFile(t *testing.T) {
	path := filepath.Join(t.TempDir(), "reports.log")
	log := ReportLog{path: path}
	t.Cleanup(log.close)
	log.poll()
	if info := log.infoSnapshot(); !info.Enabled || info.Count != 0 || info.Problem == "" ||
		strings.Contains(info.Problem, path) {
		t.Fatalf("unexpected missing-file status: %+v", info)
	}

	line := lossLine(2)
	cut := len(line) / 2
	writeReportFixture(t, path, metadataLine+"\n"+lossLine(1)+"\n"+line[:cut])
	checkRecentReports(t, &log, 1)
	appendReportFixture(t, path, line[cut:]+"\n")
	checkRecentReports(t, &log, 2, 1)
	checkRecentReports(t, &log, 2, 1)

	appendReportFixture(t, path, lossLine(90)[:cut])
	checkRecentReports(t, &log, 2, 1)
	if err := os.Rename(path, path+".old"); err != nil {
		t.Fatal(err)
	}
	writeReportFixture(t, path, lossLine(3)+"\n"+lossLine(4)+"\n")
	checkRecentReports(t, &log, 4, 3, 2, 1)

	writeReportFixture(t, path, lossLine(5)+"\n")
	checkRecentReports(t, &log, 5, 4, 3, 2, 1)
}

func TestReportLogKeepsUnreadReportsAcrossRotation(t *testing.T) {
	t.Run("rename drains the old file", func(t *testing.T) {
		path := filepath.Join(t.TempDir(), "reports.log")
		log := ReportLog{path: path}
		t.Cleanup(log.close)
		writeReportFixture(t, path, lossLine(1)+"\n")
		checkRecentReports(t, &log, 1)

		appendReportFixture(t, path, lossLine(2)+"\n")
		if err := os.Rename(path, path+".old"); err != nil {
			t.Fatal(err)
		}
		writeReportFixture(t, path, lossLine(3)+"\n")
		checkRecentReports(t, &log, 3, 2, 1)
	})

	t.Run("copytruncate regrows past the old cursor", func(t *testing.T) {
		path := filepath.Join(t.TempDir(), "reports.log")
		log := ReportLog{path: path}
		t.Cleanup(log.close)
		writeReportFixture(t, path, lossLine(1)+"\n")
		checkRecentReports(t, &log, 1)

		writeReportFixture(t, path, lossLine(2)+"\n"+lossLine(3)+"\n")
		checkRecentReports(t, &log, 3, 2, 1)
		if !log.infoSnapshot().Partial {
			t.Fatal("copytruncate should mark history partial")
		}
	})
}

func TestReportLogBoundsOversizedInputs(t *testing.T) {
	t.Run("line limit", func(t *testing.T) {
		path := filepath.Join(t.TempDir(), "reports.log")
		log := ReportLog{path: path}
		t.Cleanup(log.close)
		writeReportFixture(t, path, strings.Repeat("x", lineLimit+1))
		checkRecentReports(t, &log)
		appendReportFixture(t, path, lossLine(1)+"\n"+lossLine(2)+"\n")
		checkRecentReports(t, &log, 2)
		if !log.infoSnapshot().Partial {
			t.Fatal("reading an oversized line should mark history partial")
		}
	})
	t.Run("read limit", func(t *testing.T) {
		path := filepath.Join(t.TempDir(), "reports.log")
		log := ReportLog{path: path}
		t.Cleanup(log.close)
		writeReportFixture(t, path, lossLine(1)+"\n"+strings.Repeat("x", int(readLimit)+1)+"\n"+lossLine(2)+"\n")
		checkRecentReports(t, &log, 2)
		if !log.infoSnapshot().Partial {
			t.Fatal("skipping unread history should mark it partial")
		}
	})
	t.Run("report limit", func(t *testing.T) {
		path := filepath.Join(t.TempDir(), "reports.log")
		log := ReportLog{path: path}
		t.Cleanup(log.close)
		var content strings.Builder
		for i := range maxReports + 2 {
			content.WriteString(lossLine(i) + "\n")
		}
		writeReportFixture(t, path, content.String())
		want := make([]int, maxReports)
		for i := range want {
			want[i] = maxReports + 1 - i
		}
		checkRecentReports(t, &log, want...)
		if !log.infoSnapshot().Partial {
			t.Fatal("dropping old reports should mark history partial")
		}
	})
}

func TestReportLogKeepsNewestValidRowsAcrossPartialBursts(t *testing.T) {
	path := filepath.Join(t.TempDir(), "reports.log")
	log := ReportLog{path: path}
	t.Cleanup(log.close)

	// Exactly 500 losses, plus unrelated lines, should fit without a warning.
	var text strings.Builder
	text.WriteString(metadataLine + "\n")
	for i := 1; i <= maxReports; i++ {
		text.WriteString(lossLine(i) + "\r\n")
	}
	next := lossLine(maxReports + 1)
	text.WriteString(next[:90])
	writeReportFixture(t, path, text.String())
	log.poll()
	first := log.recent()
	if info := log.infoSnapshot(); len(first) != maxReports || info.Partial || first[0].ID != reportID(maxReports) {
		t.Fatalf("exactly one full list: %+v", info)
	}

	// Many malformed candidates near the tail must not evict earlier rows.
	text.Reset()
	text.WriteString(next[90:] + "\n")
	for range maxReports + 7 {
		text.WriteString("malformed did not complete pipeline line\n")
	}
	last := lossLine(maxReports + 2)
	text.WriteString(last[:len(last)-3])
	appendReportFixture(t, path, text.String())
	log.poll()
	second := log.recent()
	if info := log.infoSnapshot(); len(second) != maxReports || !info.Partial || info.Problem != "" {
		t.Fatalf("after malformed burst: %+v", info)
	}
	appendReportFixture(t, path, last[len(last)-3:]+"\n")
	log.poll()
	third := log.recent()
	for shift, snapshot := range [][]Report{first, second, third} {
		if len(snapshot) != maxReports {
			t.Fatalf("snapshot %d has %d rows", shift, len(snapshot))
		}
		for i, row := range snapshot {
			if row.ID != reportID(maxReports+shift-i) {
				t.Fatalf("snapshot %d changed at row %d: %v", shift, i, row)
			}
		}
	}
}

func TestReportLogBackfillsPastMalformedCandidatesInOneRead(t *testing.T) {
	path := filepath.Join(t.TempDir(), "reports.log")
	log := ReportLog{path: path}
	t.Cleanup(log.close)
	var text strings.Builder
	for i := range 2 * maxReports {
		text.WriteString(lossLine(i) + "\n")
		if i%2 == 1 {
			text.WriteString("invalid did not complete pipeline line\n")
		}
	}
	writeReportFixture(t, path, text.String())
	want := make([]int, maxReports)
	for i := range want {
		want[i] = 2*maxReports - 1 - i
	}
	checkRecentReports(t, &log, want...)
	if !log.infoSnapshot().Partial {
		t.Fatal("a truncated history must be marked as partial")
	}
}

func TestReportLogAddCanReplaceAFullList(t *testing.T) {
	log := ReportLog{}
	log.add([]Report{{ID: reportID(0)}})
	old := log.recent()
	rows := make([]Report, maxReports+1)
	for i := range rows {
		rows[i].ID = reportID(i + 1)
	}
	log.add(rows)
	rows[len(rows)-1].ID = "changed by caller"
	current := log.recent()
	info := log.infoSnapshot()
	if len(current) != maxReports || info.Count != maxReports || !info.Partial ||
		current[0].ID != reportID(maxReports+1) || current[maxReports-1].ID != reportID(2) || old[0].ID != reportID(0) {
		t.Fatalf("expected only the latest %d reports, got %+v", maxReports, info)
	}
}

const reportTestConfig = `{
  "version":"synthetic-config",
  "unknown":"test-only-private-config-field",
  "pipelines":[{
    "name":"orders","max_seconds_to_reach_end":15,"max_tracked_events":7,"log_completions":false,
    "unknown":"test-only-private-pipeline-field",
    "services":[
       {"name":"intake","children":["review"],"required":true,"unknown":"test-only-private-service-field"},
       {"name":"review","children":[],"required":false}
    ]
  }]
}`

func TestDefinitionsExposesOnlyOperationalFields(t *testing.T) {
	if got, err := definitions(""); err != nil || got != nil {
		t.Fatalf("definitions without a path = %v, %v", got, err)
	}
	path := filepath.Join(t.TempDir(), "config.json")
	writeReportFixture(t, path, reportTestConfig)
	got, err := definitions(path)
	if err != nil {
		t.Fatal(err)
	}
	p := got["orders"]
	if len(got) != 1 || p == nil || p.Window != 15 || p.MaxTracked == nil || *p.MaxTracked != 7 ||
		p.LogCompletions == nil || *p.LogCompletions || !reflect.DeepEqual(p.Services, []Service{
		{Name: "intake", Required: true, Children: []string{"review"}},
		{Name: "review", Children: []string{}},
	}) {
		t.Fatalf("wrong visible definition: %+v", p)
	}
	data, err := json.Marshal(got)
	if err != nil {
		t.Fatal(err)
	}
	if text := string(data); strings.Contains(text, "test-only-private") || strings.Contains(text, path) {
		t.Errorf("definition exposed private input: %s", text)
	}
}

func TestDefinitionsRejectsInvalidConfiguration(t *testing.T) {
	for name, content := range map[string]string{
		"malformed JSON":          `{"pipelines":[`,
		"invalid UTF-8":           strings.Replace(reportTestConfig, "orders", "\xfforders", 1),
		"unpaired surrogate":      strings.Replace(reportTestConfig, "orders", `orders\ud800`, 1),
		"mismatched surrogate":    strings.Replace(reportTestConfig, "orders", `orders\ud800\u0061`, 1),
		"empty pipelines":         `{"version":"valid-version","pipelines":[]}`,
		"blank pipeline":          strings.Replace(reportTestConfig, `"name":"orders"`, `"name":" "`, 1),
		"zero window":             strings.Replace(reportTestConfig, `"max_seconds_to_reach_end":15`, `"max_seconds_to_reach_end":0`, 1),
		"zero cap":                strings.Replace(reportTestConfig, `"max_tracked_events":7`, `"max_tracked_events":0`, 1),
		"duplicate service":       strings.Replace(reportTestConfig, `"name":"review"`, `"name":"intake"`, 1),
		"unknown child":           strings.Replace(reportTestConfig, `"children":["review"]`, `"children":["missing"]`, 1),
		"missing version":         strings.Replace(reportTestConfig, `"version":"synthetic-config",`, "", 1),
		"null version":            strings.Replace(reportTestConfig, `"version":"synthetic-config"`, `"version":null`, 1),
		"numeric version":         strings.Replace(reportTestConfig, `"version":"synthetic-config"`, `"version":1`, 1),
		"missing required":        strings.Replace(reportTestConfig, `,"required":false`, "", 1),
		"null required":           strings.Replace(reportTestConfig, `"required":false`, `"required":null`, 1),
		"string required":         strings.Replace(reportTestConfig, `"required":false`, `"required":"false"`, 1),
		"uppercase required only": strings.Replace(reportTestConfig, `"required":true`, `"REQUIRED":true`, 1),
		"duplicate required":      strings.Replace(reportTestConfig, `"required":true`, `"required":true,"required":false`, 1),
		"missing children":        strings.Replace(reportTestConfig, `,"children":[]`, "", 1),
		"null children":           strings.Replace(reportTestConfig, `"children":[]`, `"children":null`, 1),
		"string children":         strings.Replace(reportTestConfig, `"children":[]`, `"children":"review"`, 1),
		"null log_completions":    strings.Replace(reportTestConfig, `"log_completions":false`, `"log_completions":null`, 1),
		"string log_completions":  strings.Replace(reportTestConfig, `"log_completions":false`, `"log_completions":"false"`, 1),
	} {
		t.Run(name, func(t *testing.T) {
			path := filepath.Join(t.TempDir(), "config.json")
			writeReportFixture(t, path, content)
			if got, err := definitions(path); err == nil || got != nil {
				t.Errorf("definitions() = %v, %v; want invalid config error", got, err)
			}
		})
	}
}

func TestDefinitionsIgnoresCaseVariantsOfKnownFields(t *testing.T) {
	path := filepath.Join(t.TempDir(), "config.json")
	content := strings.Replace(reportTestConfig, `"required":true`, `"required":true,"REQUIRED":false`, 1)
	writeReportFixture(t, path, content)
	got, err := definitions(path)
	if err != nil {
		t.Fatal(err)
	}
	if p := got["orders"]; p == nil || len(p.Services) != 2 || !p.Services[0].Required {
		t.Fatalf("unknown uppercase field changed the service requirement: %+v", p)
	}
}

func TestConfigEscapes(t *testing.T) {
	path := filepath.Join(t.TempDir(), "config.json")
	writeReportFixture(t, path, strings.Replace(reportTestConfig, "orders", `\ud83d\udce6-\\ud800-\ufffd`, 1))
	got, err := definitions(path)
	if err != nil || got[`📦-\ud800-�`] == nil {
		t.Fatalf("valid escaped pipeline name failed to round trip: %v, %v", got, err)
	}
}

func TestDefinitionsDefaultsAndMissingFile(t *testing.T) {
	path := filepath.Join(t.TempDir(), "config.json")
	if got, err := definitions(path); got != nil || !os.IsNotExist(err) {
		t.Fatalf("missing explicit config = %v, %v", got, err)
	}
	content := strings.NewReplacer(
		`"version":"synthetic-config"`, `"version":""`,
		`"max_tracked_events":7`, `"max_tracked_events":null`,
		`"log_completions":false,`, "",
	).Replace(reportTestConfig)
	writeReportFixture(t, path, content)
	got, err := definitions(path)
	if err != nil {
		t.Fatal(err)
	}
	p := got["orders"]
	if p == nil || p.MaxTracked != nil || p.LogCompletions != nil || len(p.Services) != 2 ||
		p.Services[1].Required || p.Services[1].Children == nil || len(p.Services[1].Children) != 0 {
		t.Fatalf("expected omitted log/cap defaults and explicit optional terminal service: %+v", p)
	}
}
