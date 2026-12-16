"""Reconstruct an encore poll from a saved JSONL file without contacting any service."""

import argparse
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
from typing import Dict

HERE = Path(__file__).resolve().parent
SONGS = ("Comet", "Firefly")
STEPS = ("stored", "counted")
MAX_BYTES = 1024 * 1024
MAX_IDS = 100


@dataclass
class Tap:
    song: str = ""
    first: Dict[str, int] = field(default_factory=dict)
    counts: int = 0

    def record(self, row, end):
        step = row.get("step")
        if step not in ("received", *STEPS):
            raise ValueError("expected received, stored or counted")
        keys = {"at_ms", "id", "step"}
        if step == "received":
            keys.add("song")
            if row.get("song") not in SONGS:
                raise ValueError("expected Comet or Firefly on receipt")
            if self.song and self.song != row["song"]:
                raise ValueError("the same tap requested two songs")
            self.song = row["song"]
        if row.keys() != keys:
            raise ValueError("unexpected or missing observation fields")
        at = row["at_ms"]
        if type(at) is not int or not 0 <= at < end:
            raise ValueError("at_ms must be an integer in the capture")
        self.first[step] = min(self.first.get(step, end), at)
        self.counts += int(step == "counted")

    def missing(self, cutoff):
        return [step for step in STEPS if self.first.get(step, cutoff) >= cutoff]


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate field")
    return obj


def objects(path):
    with path.open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("use a capture of at most 1 MiB")
    for i, line in enumerate(data.splitlines(), 1):
        try:
            row = json.loads(line.decode("utf-8"), object_pairs_hook=unique)
        except (ValueError, RecursionError):
            raise ValueError(f"line {i} needs one UTF-8 JSON object with unique fields") from None
        if not isinstance(row, dict):
            raise ValueError(f"line {i} needs one JSON object")
        yield i, row


def audit(path, wait_ms=0):
    rows = objects(path)
    _, header = next(rows, (0, {}))
    if header.keys() != {"close_ms", "end_ms"}:
        raise ValueError("line 1 needs close_ms and end_ms")
    close, end = header["close_ms"], header["end_ms"]
    if (type(close) is not int or type(end) is not int or not 0 < close <= end
            or type(wait_ms) is not int or not 0 <= wait_ms <= end - close):
        raise ValueError("use integer milliseconds with 0 < close <= close + wait <= end")
    taps = {}
    for i, row in rows:
        key = row.get("id")
        if not isinstance(key, str) or not re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}", key):
            raise ValueError(f"line {i} needs a short tap ID")
        if key not in taps:
            if len(taps) >= MAX_IDS:
                raise ValueError(f"use at most {MAX_IDS} distinct tap IDs")
            taps[key] = Tap()
        try:
            taps[key].record(row, end)
        except ValueError as error:
            raise ValueError(f"line {i}: {error}") from None

    # Read all workers before comparing timestamps. File order can reflect
    # when a buffer flushed. An unpaired record has no eligibility timestamp.
    for tap in taps.values():
        if "received" not in tap.first or min(tap.first.values()) < tap.first["received"]:
            raise ValueError("every tap needs a receipt at or before its other observations")
    order = sorted(taps, key=lambda key: (taps[key].first["received"], key))
    board_ms = close + wait_ms
    summary = {"close_ms": close, "board_ms": board_ms, "end_ms": end,
               "board": dict.fromkeys(SONGS, 0), "end": dict.fromkeys(SONGS, 0)}
    results = []
    for key in order:
        tap = taps[key]
        if tap.first["received"] >= close:
            continue
        # A fresh ordinal connects the two snapshots without exposing the input ID.
        result = {"number": len(results) + 1, "song": tap.song,
                  "first_ms": tap.first, "counted_lines": tap.counts}
        for side, cutoff in (("board", board_ms), ("end", end)):
            missing = tap.missing(cutoff)
            result[side + "_missing"] = missing
            if "counted" not in missing:
                summary[side][tap.song] += 1
        results.append(result)
    if not results:
        raise ValueError("expected at least one tap before close")
    return dict(summary, eligible=len(results), excluded=len(taps) - len(results), rows=results)


def describe(result, events=None):
    noun = "tap" if result["eligible"] == 1 else "taps"
    print(f"{result['eligible']} eligible {noun}, {result['excluded']} received at or after close")
    for side in ("board", "end"):
        tally = result[side]
        leader = "tie" if len(set(tally.values())) == 1 else max(tally, key=tally.get) + " leads"
        print(f"{side:5} before {result[side + '_ms']} ms   "
              f"Comet {tally['Comet']}   Firefly {tally['Firefly']}   {leader}")
    lines = sum(row["counted_lines"] for row in result["rows"])
    counted = sum(result["end"].values())
    print(f"{lines} counted {'line' if lines == 1 else 'lines'} for "
          f"{counted} distinct eligible {'tap' if counted == 1 else 'taps'}")
    print("Missing checks per tap (board -> end)")
    for row in result["rows"]:
        number = row["number"]
        event = f"  {events[number]}" if events else ""
        left = ", ".join(row["board_missing"]) or "none"
        right = ", ".join(row["end_missing"]) or "none"
        print(f"  {number:3}  {row['song']:7}{event}  {left} -> {right}")


def arguments(parser):
    parser.add_argument("file", type=Path, nargs="?", default=HERE / "show.jsonl",
                        help="one poll capture (default: show.jsonl)")
    parser.add_argument("--wait-ms", type=int, default=0,
                        help="delay displaying results, without accepting later taps")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    arguments(parser)
    parser.add_argument("--json", action="store_true", help="return a machine-readable summary")
    args = parser.parse_args()
    try:
        result = audit(args.file, args.wait_ms)
    except OSError:
        parser.exit(2, "Could not read the capture.\n")
    except ValueError as error:
        parser.exit(2, f"Invalid capture: {error}\n")
    if args.json:
        print(json.dumps(result, sort_keys=True))
    else:
        describe(result)


if __name__ == "__main__":
    main()
