# Which song gets the encore?

[All examples](../../examples/README.md) · [Offline poll](index.html) · [Saved log](../../examples/encore/show.jsonl)

The audience has 30 seconds to vote. **Comet leads 2–1** when voting
closes. Wait 251 milliseconds to show the score and **Firefly leads 3–2**.
The same six taps were eligible both times.

## Change the time on the stage display

Download [index.html](index.html) with **Download raw file** on GitHub.
Open it locally and press **Next change** three times.

| Wait | Score | What changed |
| ---: | --- | --- |
| 0 ms | Comet 2–1 | Three taps have been counted. |
| 1 ms | Tied 2–2 | Tap 4 reached the counter exactly at close. |
| 31 ms | Tied 2–2 | Storage confirmed tap 5. |
| 251 ms | Firefly 3–2 | The counter added tap 5. |

The display includes results strictly before its cutoff. Tap 5 counted
at 30.250 s, so it first appears at 30.251 s. Waiting never reopens voting.

![At close, tap 5 has only reached the app. The full log also shows storage and counting.](stage.png)

Select **End of log**, then tap 6. It was for Comet. The log lists tap 1
twice and the score counts it once. Tap 6 still has no count.
**One unresolved tap could tie the poll.**

## Trace one tap through Nomarch

```sh
make encore
```

Open the printed URL. In **Loss reports**, find tap 5's UUID from the
terminal and choose **Look up this UUID**. Repeat with tap 6.

| Tap | At display time | At the end of the log |
| --- | --- | --- |
| 5 | Missing `stored` and `counted` | Complete |
| 6 | Missing `stored` and `counted` | Both still missing |

The [replay](../../examples/encore/replay.py) reads the timestamps and
sends two sets of check-ins per UUID. Nomarch reports which steps each
set lacks. Look at tap 6's write and reporting logs before retrying it.
Press Ctrl+C to stop.

## Try a saved log

With Python 3.9+ alone, run this from the repository root.

```sh
python3 -B examples/encore/audit.py --wait-ms 251
```

Pass a [JSON Lines capture](../../examples/encore/show.jsonl) as the
first argument to check your own synthetic data. Use `--json` for
per-tap timestamps. The [checker](../../examples/encore/audit.py)
accepts up to 100 distinct tap IDs and 1 MiB of input.
