"""Compare the encore scoreboard and the full capture on a disposable Nomarch server."""

import argparse
from http.client import HTTPException
import json
import signal
import sys

from audit import HERE, arguments, audit, describe

sys.path.insert(0, str(HERE.parent / "use-cases"))
from paired import replay, terminate


def observations(result):
    # Both views start with the same eligible taps. Only the evidence cutoff changes.
    return {
        row["number"]: {
            "encore-" + side: {step for step, at in row["first_ms"].items()
                               if at < result[side + "_ms"]}
            for side in ("board", "end")
        }
        for row in result["rows"]
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    arguments(parser)
    parser.add_argument("--keep-open", action="store_true", help="inspect each pair in Nomarch UI")
    args = parser.parse_args()
    try:
        result = audit(args.file, args.wait_ms)
    except OSError:
        parser.exit(2, "Could not read the capture.\n")
    except ValueError as error:
        parser.exit(2, f"Invalid capture: {error}\n")
    try:
        config = json.loads((HERE / "config.json").read_text(encoding="utf-8"))
        with replay(config, observations(result), args.keep_open) as events:
            describe(result, events)
            noun = "tap" if len(events) == 1 else "taps"
            print(f"Verified {2 * len(events)} Nomarch reports for {len(events)} eligible {noun}.")
    except KeyboardInterrupt:
        parser.exit(130, "Stopped before verification finished.\n")
    except (OSError, ValueError, RuntimeError, HTTPException) as error:
        parser.exit(2, f"Replay failed: {error}\n")


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, terminate)
    main()
