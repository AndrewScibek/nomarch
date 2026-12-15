package main

import (
	"context"
	"net/http"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
	"time"
)

func TestCompareReportsUsesExactPipelineAndID(t *testing.T) {
	a := Report{At: 43, ID: reportID(1), Pipeline: "signup"}
	b := Report{At: 42, ID: reportID(2), Pipeline: "signup"}
	other := Report{At: 23, ID: reportID(1), Pipeline: "signup", Mask: "0b0100", Missing: []string{"create", "schema"}}
	another := Report{At: 45, ID: reportID(2), Pipeline: "signup "}
	rows := compareReports([]Report{a, b}, []Report{another, other})
	want := []comparedReport{
		{Report: a, Match: &logMatch{Primary: 1, Other: 1, At: &other.At, Mask: "0b0100", Missing: []string{"create", "schema"}}},
		{Report: b},
	}
	if !reflect.DeepEqual(rows, want) {
		t.Fatalf("matched unrelated data or changed order: %+v", rows)
	}
	for _, tc := range []struct{ primary, secondary []Report }{
		{[]Report{a, a}, []Report{other}},
		{[]Report{a}, []Report{other, other}},
		{[]Report{a, a}, []Report{other, other}},
	} {
		for _, row := range compareReports(tc.primary, tc.secondary) {
			want := &logMatch{Primary: len(tc.primary), Other: len(tc.secondary)}
			if !reflect.DeepEqual(row.Match, want) {
				t.Fatalf("ambiguous match picked a mask: %+v", row.Match)
			}
		}
	}
	if rows := compareReports(nil, []Report{other}); rows == nil || len(rows) != 0 {
		t.Fatal("expected an empty array when the primary is empty")
	}
}

func TestComparisonExposesOnlyMatchingReports(t *testing.T) {
	dir := t.TempDir()
	p := &ReportLog{path: filepath.Join(dir, "private-primary")}
	c := &comparison{reader: &ReportLog{path: filepath.Join(dir, "private-other")}}
	t.Cleanup(func() { p.close(); c.reader.close() })
	writeReportFixture(t, p.path, lossLine(2)+"\n"+lossLine(1)+"\n")
	writeReportFixture(t, c.reader.path, metadataLine+"\n"+lossLine(1)+"\n"+lossLine(3)+"\n")
	p.poll()
	c.poll(p)
	d := dashboard{history: &History{interval: 5 * time.Second}, reports: p, comparison: c}
	handler := d.routes()
	state := dashboardRequest(handler, http.MethodGet, "/api/state")
	v := dashboardJSON[View](t, state)
	if v.Log.Count != 2 || v.Comparison == nil || v.Comparison.Count != 2 || v.Comparison.Problem != "" {
		t.Fatalf("bad reader status: %+v / %+v", v.Log, v.Comparison)
	}
	rec := dashboardRequest(handler, http.MethodGet, "/api/reports")
	reports := dashboardJSON[[]comparedReport](t, rec)
	if len(reports) != 2 || reports[0].ID != reportID(1) || reports[0].Match == nil ||
		reports[0].Match.Other != 1 || reports[1].ID != reportID(2) || reports[1].Match != nil {
		t.Fatalf("unexpected report matches: %+v", reports)
	}
	for _, private := range []string{p.path, c.reader.path, reportID(3), "synthetic-report-probe"} {
		if strings.Contains(rec.Body.String(), private) || strings.Contains(state.Body.String(), private) {
			t.Fatal("exposed a private path, metadata or unrelated ID")
		}
	}
	if err := os.Remove(c.reader.path); err != nil {
		t.Fatal(err)
	}
	c.poll(p)
	info, rows := c.snapshot()
	if info.Problem == "" || strings.Contains(info.Problem, dir) || len(rows) != 2 || rows[0].Match != nil {
		t.Fatal("unavailable second log must hide stale matches and keep primary rows")
	}
}

func TestComparisonRejectsAliasesAcrossRotation(t *testing.T) {
	dir := t.TempDir()
	p := &ReportLog{path: filepath.Join(dir, "primary")}
	path := filepath.Join(dir, "second")
	c := &comparison{reader: &ReportLog{path: path}}
	t.Cleanup(func() { p.close(); c.reader.close() })
	writeReportFixture(t, p.path, lossLine(1)+"\n")
	writeReportFixture(t, path, lossLine(1)+"\n")
	p.poll()
	c.poll(p)
	if _, rows := c.snapshot(); rows[0].Match == nil {
		t.Fatal("expected match across separate files")
	}
	if err := os.Remove(path); err != nil {
		t.Fatal(err)
	}
	if err := os.Link(p.path, path); err != nil {
		t.Skipf("hard links unsupported on this filesystem: %v", err)
	}
	c.poll(p)
	info, rows := c.snapshot()
	if info.Count != 0 || !strings.Contains(info.Problem, "same file") || rows[0].Match != nil {
		t.Fatal("hard link must not count as evidence of split routing")
	}
	if err := os.Remove(path); err != nil {
		t.Fatal(err)
	}
	writeReportFixture(t, path, lossLine(2)+"\n")
	c.poll(p)
	info, rows = c.snapshot()
	if info.Count != 1 || info.Problem != "" || rows[0].Match != nil {
		t.Fatal("previous alias leaked across recovery")
	}
}

func TestComparisonTracksRetainedFilesAfterPathsCross(t *testing.T) {
	for _, fromPrimary := range []bool{false, true} {
		dir := t.TempDir()
		p := &ReportLog{path: filepath.Join(dir, "primary")}
		c := &comparison{reader: &ReportLog{path: filepath.Join(dir, "other")}}
		t.Cleanup(func() { p.close(); c.reader.close() })
		writeReportFixture(t, p.path, lossLine(1)+"\n")
		writeReportFixture(t, c.reader.path, lossLine(2)+"\n")
		p.poll()
		c.poll(p)

		// One file becomes the other reader's new input. Give the
		// replacement a genuine match to the file that rotated away.
		moved, kept, genuine := c.reader.path, p.path, 1
		if fromPrimary {
			moved, kept, genuine = p.path, c.reader.path, 2
		}
		if err := os.Rename(kept, kept+".old"); err != nil {
			t.Fatal(err)
		}
		if err := os.Rename(moved, kept); err != nil {
			t.Fatal(err)
		}
		writeReportFixture(t, moved, lossLine(genuine)+"\n")
		p.poll()
		c.poll(p)
		info, rows := c.snapshot()
		if !info.Partial || info.Problem != "" || len(rows) != 2 {
			t.Fatalf("from primary %t: expected two rows and limited history: %+v", fromPrimary, info)
		}
		for _, r := range rows {
			if (r.Match != nil) != (r.ID == reportID(genuine)) {
				t.Fatalf("from primary %t: unexpected match for %s: %+v", fromPrimary, r.ID, r.Match)
			}
		}
		p.poll()
		c.poll(p)
		again, same := c.snapshot()
		if again != info || len(same) != len(rows) || &same[0] != &rows[0] {
			t.Fatal("a quiet poll should reuse the comparison and keep the limited-history flag")
		}
		appendReportFixture(t, p.path, lossLine(3)+"\n")
		appendReportFixture(t, c.reader.path, lossLine(3)+"\n")
		p.poll()
		c.poll(p)
		_, updated := c.snapshot()
		if len(updated) != 3 || updated[0].ID != reportID(3) || updated[0].Match == nil {
			t.Fatal("unrelated new UUID should match across the distinct files after rotation")
		}
	}
}

func TestComparisonFlags(t *testing.T) {
	for _, opts := range []options{
		{demo: true, compareReports: "other"},
		{compareReports: "other"},
		{reports: "same", compareReports: "same"},
	} {
		opts.interval, opts.listen = 5*time.Second, "127.0.0.1:0"
		ctx, cancel := context.WithCancel(context.Background())
		cancel()
		err := run(ctx, opts)
		if err == nil || (!strings.Contains(err.Error(), "-compare-reports") && !strings.Contains(err.Error(), "-demo")) {
			t.Fatalf("did not reject incompatible options: %v", err)
		}
	}
}
