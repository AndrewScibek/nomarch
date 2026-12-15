# What changes when a new loss arrives?

[Operator guide](operations.md#report-retention) · [File reader](report-reader.md) · [Refresh costs](performance.md) · [Trial data](benchmarks/refresh.csv)

Imagine a signup import that leaves 500 customers waiting for owner
access. Keep **Loss reports** open while you check the identity worker.
The dashboard continues to update the counters and the time range.
Once the tab has all 500 reports, a quiet refresh needs **no report
request**. If another signup expires, the tab can download just that
one report and keep the newest 499 it already has.

```mermaid
sequenceDiagram
    participant Tab as Browser tab
    participant UI as Nomarch UI
    Tab->>UI: Get state
    UI-->>Tab: 500 losses retained, version A
    Tab->>UI: Get reports
    UI-->>Tab: All 500 rows, version A
    Tab->>UI: Refresh state
    UI-->>Tab: Same version A
    Note over Tab: Reapply the time filter
    Tab->>UI: Refresh state
    UI-->>Tab: 500 losses retained, version B
    Tab->>UI: Get reports after A
    UI-->>Tab: 1 new row, keep 499, version B
    Note over Tab: Drop the oldest row
```

In a Chromium check, a full list of 500 generated tenant-onboarding
reports took 83,502 bytes of JSON. Over 12 quiet refreshes, both
**Overview** and **Loss reports** went from downloading 1,002,024
bytes of repeated report data per tab to zero. A single new loss
took **189 bytes**. Four arrivals after a file rotation took **690
bytes**. The UI still requested the current state every time. These
figures exclude headers, the state response and initial page assets.

The tab keeps its copy in memory. Switching to **Connection** or the
unfiltered **Pipelines** list drops it after that view loads. A return
to **Loss reports** starts with a fresh list. The report reader still
follows the [same files and retention limits](operations.md#report-retention).

## Reading updates from the API

A plain `GET /api/reports` returns a full JSON array, newest first.
If you only read it occasionally, that is all you need.

For a client that already polls `/api/state`, check the
`Nomarch-Report-Version` response header on both endpoints.

1. Save the entire array together with the header from **the reports
   response**. A collection can finish between the state and reports
   requests. Keep the unfiltered list so a later view can select
   different times or pipelines.
2. If the next state carries the same nonempty version, reuse the
   list. Apply the new time bounds, pipeline and search again. Older
   reports can leave the rolling window while the list stays unchanged.
3. For a changed single log, send the saved value as the
   `Nomarch-Report-After` request header to `GET /api/reports`. Pass it
   back unchanged. It marks a position in the log reader's retained
   rows. The server keeps no per-client record of past requests.
4. Replace the list if the response is an array. For an object with
   `rows` and `keep`, put `rows` first, then the first `keep` entries
   of the previous list. For example, starting from `[C, B, A]`, a new
   row `D` and `keep = 2` produce `[D, C, B]`. Preserve repeats, even if
   two lines have the same UUID and timestamp.
5. Save the new version with the reconstructed list. If a header is
   missing, the response is malformed or `keep` exceeds what you have,
   request a full list without the optional header. The dashboard clears
   failed updates and retries on its next refresh.

A new UI process starts a new session. If the previous list has fallen
entirely outside retention, the UI sends a full array. With
[log comparison](operations.md#compare-loss-reports), a new line in
the second log can change an old row's match. The browser therefore
refreshes the entire array whenever the comparison changes. Both
endpoints retain `Cache-Control: no-store`.

## Cost per refresh

The [Go benchmark](https://github.com/AndrewScibek/nomarch/blob/525f69b99e972488c54ea1deee7d6bf0c0806ee5/ui/report_refresh_bench_test.go) replays an already
open **Loss reports** tab with 15 minutes selected across eight demo
pipelines. Each refresh includes the state request and any request
for reports. The last four workloads start with 500 rows.

| New reports | Handler time, before → after | Paired change | JSON bytes, before → after | Allocated bytes, before → after |
| --- | ---: | ---: | ---: | ---: |
| None, empty log | 22.8 → 20.1 µs | −12.3% | 6,060 → 6,057 | 24,255 → 17,935 |
| None, one row | 22.7 → 19.5 µs | −13.5% | 6,226 → 6,057 | 24,463 → 17,934 |
| None, full list | 133.7 → 19.6 µs | −85.3% | 89,561 → 6,059 | 163,452 → 17,929 |
| One every 12 refreshes | 136.7 → 21.6 µs | −84.3% | 89,560 → 6,074 | 163,452 → 18,519 |
| One each refresh | 141.0 → 31.2 µs | −77.6% | 89,560 → 6,247 | 163,452 → 25,017 |
| All 500 each refresh | 144.3 → 145.1 µs | +0.1% | 89,560 → 89,560 | 163,452 → 164,004 |

Replacing every row saves no response bytes. Handler time improved in
six pairs and worsened in six. Median paired allocation volume rose
0.34%. Both workloads that fetch reports on every refresh made 97
allocations per refresh, up from 88. With one new row those allocations
were much smaller.

The table covers **172,800 refreshes** in 12 pairs of builds, six
workloads and 1,200 refreshes per run. The earlier build fetched the
list on all 86,400 refreshes. The updated build fetched it 30,000
times across these same workloads. Values are medians of the
per-run averages rounded for display. Percentages are medians of the
changes within each pair. Build order alternated. The recorder
includes HTTP routing, encoding, copying the response into memory and
adding prebuilt rows. It excludes file parsing, network transfer,
browser rendering and initial page load. JSON sizes exclude headers.

## Repeat the comparison

From `ui/`, run `python3 -B docs/benchmarks/refresh.py` to check and
summarize the [recorded rows](benchmarks/refresh.csv). From the
repository root, use Bash to repeat both builds with the same benchmark.
The recorded run used Go 1.26.7 on Linux x86-64 and a Core i7-14700F.
Choose an available logical CPU. Other activity can affect elapsed time.

```bash
set -euo pipefail
cpu=20
dir=$(mktemp -d)
export GOMAXPROCS=1
before=bde6c2ca632760248a48dfb5d15b34b059e5c853
after=525f69b99e972488c54ea1deee7d6bf0c0806ee5
mkdir "$dir/before" "$dir/after"
git archive "$before:ui" | tar -xf - -C "$dir/before"
git archive "$after:ui" | tar -xf - -C "$dir/after"
cp "$dir/after/report_refresh_bench_test.go" "$dir/before/"
for side in before after; do
  (cd "$dir/$side" && go test -c -trimpath -o "$dir/$side.test" .)
done
for pair in {1..12}; do
  order=(before after)
  if (( pair % 2 == 0 )); then order=(after before); fi
  for side in "${order[@]}"; do
    taskset -c "$cpu" nice -n 14 "$dir/$side.test" -test.run '^$' \
      -test.cpu=1 -test.bench '^BenchmarkReportRefresh$' -test.benchmem \
      -test.benchtime 1200x > "$dir/$pair-$side.txt"
  done
done
cp ui/docs/benchmarks/{views,refresh}.py "$dir/"
python3 -B "$dir/refresh.py" --collect "$dir" > "$dir/refresh.csv"
python3 -B "$dir/refresh.py"
echo "$dir"
```
