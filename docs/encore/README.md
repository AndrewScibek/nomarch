# Which song gets the encore?

[Docs](../README.md) · [Offline poll](index.html) · [Saved log](../../examples/encore/show.jsonl) · [Replay](../../examples/encore/replay.py)

A band gives the audience 30 seconds to pick **Comet** or **Firefly**.
The stage shows Comet ahead 2–1. Two seconds later, the app shows
Firefly ahead 3–2. Both displays used the same six eligible taps.

The counter logged six counts for those six taps. Tap 1 appears twice.
Tap 6 never appears in the count log, and it asked for Comet.
**One unresolved tap could still tie the poll.**

## Change the time on the stage display

Save [index.html](index.html) with **Download raw file** on GitHub.
Open it locally in a browser. The file contains the synthetic example
and works offline.

1. Pick tap 5. The app received it at 29.800 s. Only the first bit
   is set at close, so the stage mask ends in `001`. The full log has
   all three checks, `111`.
2. Use **Next change** three times. Watch when the score moves and when
   only the storage check changes.
3. Choose **End of log** and tap 6. Both masks still end in `001`.
   Check the original write and its reporting path before retrying.
   An absent line alone cannot tell you which one failed.

![The stage shows Comet ahead 2–1. Tap 5 has only a receipt at close, but all three checks by the end of the log.](stage.png)

| Wait after close | Comet | Firefly | What changed |
| ---: | ---: | ---: | --- |
| 0 ms | 2 | 1 | Three eligible taps have a count. |
| 1 ms | 2 | 2 | Tap 4 reached the counter exactly at 30.000 s. |
| 31 ms | 2 | 2 | Storage confirmed tap 5 at 30.030 s. |
| 251 ms | 2 | 3 | The counter included tap 5 at 30.250 s. |
| 2,000 ms | 2 | 3 | The capture ends with no write or count for tap 6. |

Each view includes observations **strictly before** its cutoff. The
observations use whole milliseconds. A count at 30.250 s first appears
at 30.251 s. Tap 7 arrived at 30.000 s, after eligibility ended. Waiting
to announce the result never reopens voting.

## Trace one tap through Nomarch

Run from the repository root with stable Rust, Go 1.23+, Make and
Python 3.9+. This starts a temporary Nomarch server and dashboard on
loopback, checks 12 reports and prints the local URL.

```sh
make encore
```

Each eligible tap gets a fresh UUID. Two pipelines receive observations
for that UUID, one using the evidence available for the stage and the
other using everything in the capture.

```mermaid
flowchart LR
    T["Tap 5<br/>one UUID"] --> A["encore-board<br/>before 30.000 s"]
    T --> B["encore-end<br/>before 32.000 s"]
    A --> C["received"]
    C --> D["001 · missing stored and counted"]
    B --> E["received, stored, counted"]
    E --> F["111 · complete"]
```

1. In **Loss reports**, choose **Combinations**. Two `encore-board`
   reports lack both `stored` and `counted`. These are taps 5 and 6.
2. Select the one with tap 5's UUID from the terminal. Choose **Look up
   this UUID** and expand both **Observed mask** rows. `encore-end`
   completed. Its report can appear first because Nomarch reports a
   completion immediately and waits for expiry to list missing work.
3. Paste tap 6's UUID into the lookup. The same two checks are missing
   in both pipelines. More time helped tap 5. The log provides no such
   evidence for tap 6.
4. Stop with Ctrl+C. To see a different delay, expand **Replay this
   setting in Nomarch** on the offline page and run its command.

<img src="tap-five.png" width="510" alt="One UUID completed on encore-end. Its earlier stage snapshot on encore-board lacks stored and counted.">

The example reads timestamps and computes scores locally. Nomarch
matches service check-ins by UUID and names the missing ones. Its
[two-second tracking windows](../../examples/encore/config.json) give
the local replay time to send each batch. **The server clock starts at
the first check-in for each ID.** It cannot reconstruct the concert
clock from a burst of historical requests. The replay selects each
view's observations before sending them.

## Try a saved log

The [audit command](../../examples/encore/audit.py) needs only Python.
Try the included capture with and without a delay, then ask for JSON
to see the timestamps and missing checks per tap.

```sh
python3 -B examples/encore/audit.py
python3 -B examples/encore/audit.py --wait-ms 300
python3 -B examples/encore/audit.py --wait-ms 300 --json
```

For a smaller test, save these lines as `poll.jsonl` outside the
checkout. One tap reaches the counter at the exact cutoff. The other
has only a receipt.

```jsonl
{"close_ms":500,"end_ms":700}
{"at_ms":350,"id":"a","step":"received","song":"Comet"}
{"at_ms":410,"id":"a","step":"stored"}
{"at_ms":480,"id":"b","step":"received","song":"Firefly"}
{"at_ms":500,"id":"a","step":"counted"}
```

```sh
python3 -B examples/encore/audit.py /path/to/poll.jsonl --wait-ms 1
cargo build --release --locked
python3 -B examples/encore/replay.py /path/to/poll.jsonl --wait-ms 1
```

With that one millisecond, both views show Comet ahead 1–0. The
replay checks four Nomarch reports, then exits. It sends only pipeline
and service names plus new UUIDs. The song labels stay in the local
summary. Use synthetic aliases and keep the input outside version control.

- Use one poll and a common time origin. The first line sets a positive
  close time and the exclusive end of the capture. Use integer milliseconds
  throughout. The wait can range from zero to `end_ms - close_ms`.
- Give each tap an ID of 1–64 ASCII letters, digits, dots, underscores
  or hyphens, beginning with a letter or digit. Reuse it across workers.
  Only `received` carries a song, either `Comet` or `Firefly`.
- A record can appear out of order. The first timestamp for each step
  wins. Conflicting songs, steps before receipt and observations outside
  the capture are errors. An observed count contributes to the score
  even if the storage confirmation is missing. Nomarch still flags that gap.
- The checker accepts up to 100 distinct IDs, including excluded taps,
  in at most 1 MiB of UTF-8 JSON Lines. It needs at least one eligible
  tap. It numbers eligible taps by first receipt, then by ID. Invalid
  input exits with 2. Success means the replay matched the evidence.
  You still decide whether enough taps are accounted for to announce a result.

## Use the same check in a SaaS app

For a monthly export, freeze the list of accepted jobs when the customer
opens the report. Compare the files available then with the files
available at the end of the retry period. A job present in both views
but downloadable only later points to delay. A job still missing its
storage check needs a closer look at the write. The
[download example](../use-cases.md#saas-export) also verifies the file's
contents. For an application that already emits check-ins, compare
[batch sizes and flush delays](../batching.md).

To check the offline page after changing the example, run
`node docs/encore/check.cjs` with Playwright Core, its Chromium browser
and Python installed. It compares all 2,001 display times with the
checker and exercises keyboard and touch navigation.
