# Should we ship search if the pass rate stayed the same?

[Docs](README.md) · [Course search](../examples/search-upgrade/course_search.py) · [Replay](../examples/search-upgrade/replay.py) · [Configuration](../examples/search-upgrade/config.json)

A course platform wants `Resume clinic` to find **Résumé clinic**.
The new search service handles accents and returns HTTP 200 on every
test. Both versions pass three of five probes. Would you switch traffic?

Try `C++`. The candidate returns **C, C++ and C#** for an exact-title
search. Removing punctuation made three course titles share a key.
An improvement and a regression canceled each other out in the total.

```mermaid
flowchart LR
    Q["C++ probe<br/>one UUID"] --> A["Current key<br/>c++"]
    Q --> B["Candidate key<br/>c"]
    A --> C["C++"]
    B --> D["C, C++ and C#"]
    C --> E["Completed"]
    D --> F["Missing no-extras"]
```

## Follow one search through both versions

From the repository root, use stable Rust, Python 3.9+, Go 1.23+ and Make.

```sh
make search-upgrade
```

The example sends ten searches to two versions of a local HTTP endpoint.
It replays the answers into two Nomarch pipelines, checks ten reports
and prints a temporary dashboard URL. Allow a few seconds after the build.

1. Open **Loss reports**. There are two losses per version. Select the
   `search-candidate` row missing `no-extras`. The terminal calls this
   probe `plus`.
2. Choose **Look up this UUID**. The current version completed. The
   candidate found the course, then failed the check for extra results.
3. Paste the UUID for `accent` and press Enter. The candidate is the one
   that completed this time. Try `recent` to see a miss on both versions.
4. Press Ctrl+C in the terminal to stop both processes and remove their
   temporary data.

<img src="images/search-upgrade.png" width="490" alt="The same UUID completed on search-current and missed no-extras on search-candidate. The candidate's observed mask ends in 0111.">

| Probe | Search | Current | Candidate |
| --- | --- | --- | --- |
| `plus` | `C++` | C++ | C, C++ and C# |
| `accent` | `Resume clinic` | Empty | Résumé clinic |
| `recent` | `Rust` | Empty | Empty |
| `case` | `PYTHON` | Python | Python |
| `empty` | `Watercolor` | Empty as expected | Empty as expected |

Both indexes were built before the Rust course was added. Rolling back
would fix the extra languages, lose the accent improvement and leave
Rust missing. Preserve punctuation when matching titles and rebuild the
index from the complete catalog. The repaired candidate passes all five.

## Use it in CI

The terminal replay only needs Rust and Python. The first run verifies
the example and exits successfully even though the candidate has two
failures. Add `--gate` to require **every candidate probe** to pass.

```sh
cargo build --release --locked
python3 -B examples/search-upgrade/replay.py
python3 -B examples/search-upgrade/replay.py --fixed --gate
```

To see a failed build, run `python3 -B examples/search-upgrade/replay.py --gate`.
An exit status of 1 means the candidate missed at least one requirement,
including a problem it shares with the current version. Invalid input
or an unverified run exits with 2. The example runner makes this release
decision after checking the reports. Nomarch itself never switches traffic.

## Try saved results from your own service

The [local search](../examples/search-upgrade/course_search.py) prints
the input format with `python3 -B examples/search-upgrade/course_search.py`.
You can skip the search service entirely. Save the following as
`results.json` outside the repository and pass its path to `--snapshot`.

```json
{
  "expected":  {"title": ["a"], "popular": ["b", "c"], "no-hit": []},
  "current":   {"title": ["a"], "popular": ["b", "c"], "no-hit": []},
  "candidate": {"title": ["a", "a"], "popular": ["c", "b"]}
}
```

```sh
python3 -B examples/search-upgrade/replay.py --snapshot /path/to/results.json
```

- `title` returned a duplicate. The candidate misses `no-extras`.
- `popular` passes. This check compares membership and duplicates.
  Use a separate ranking check when the first result matters.
- `no-hit` has no candidate reply. Its report misses `answered`,
  `expected-present` and `no-extras`. An explicit `[]` would have passed.

Add `--keep-open` after `make build` to browse those pairs. Use
`--gate` instead for an automated check. Fix the duplicate and add
`"no-hit": []` to the candidate to make this sample pass.

Supply 1–100 planned names in `expected`. Start each with an ASCII
letter or digit, then use letters, digits, dots, underscores or hyphens
up to 64 characters total. Each list holds nonblank string IDs.
Expected IDs must be unique. Both versions use names from the plan.
A missing key in a version means no usable response was captured.
Use synthetic aliases and keep these files out of source control.

## What to carry into a real rollout

Assign one fresh UUID per planned search and send `planned` to both
pipelines. Pass that UUID to each worker, even if the workers run in
different services. Have each version report `answered` after a usable
reply, `expected-present` when it finds every required ID and `no-extras`
when every returned ID is allowed and appears once. Keep the expected
list independent of both implementations. Otherwise a shared omission
like Rust could pass unnoticed.

The runner sends only the UUID batches and fixed pipeline and service
names to Nomarch. It keeps the mapping from probe names to UUIDs in
the terminal output. Its two-second [tracking window](operations.md#configure-the-process)
covers a replay of captured results. To monitor live requests, start
tracking before dispatch and choose a deadline that includes queueing,
search and verification. For a different problem, [check whether an old
update overwrites a newer listing](use-cases.md#catalog-change).
