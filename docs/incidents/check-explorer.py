"""Compare the offline examples with fresh, synthetic loopback runs."""

import argparse
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
import uuid


HERE = Path(__file__).resolve().parent
PAGE = HERE / "explore.html"
START = '<script type="application/json" id="recordings">\n'
END = '\n</script>'


def record():
    import incidents
    from simulate import DEFAULT_BINARY, WINDOW, running_server

    config = incidents.configuration([])
    data = {}
    for pipeline in config["pipelines"]:
        if not all(service["required"] for service in pipeline["services"]):
            raise ValueError("These examples expect all checkpoints to be required")
        data[pipeline["name"]] = {
            "services": [service["name"] for service in pipeline["services"]],
            "items": {},
        }
    for fixed in (False, True):
        with TemporaryDirectory() as work:
            with running_server(DEFAULT_BINARY, config, Path(work)) as (_, origin, log):
                time.sleep(WINDOW + 0.1)
                results = incidents.exercise(origin, config, fixed)
                time.sleep(WINDOW + 1.5)
            with redirect_stdout(StringIO()):
                incidents.verify(log, results)
            for result in results:
                items = data[result.pipeline]["items"]
                items.setdefault(result.label, []).append({
                    "id": result.event, "mask": result.mask, "evidence": result.evidence,
                })
    return data


def normalized(data):
    # IDs are new on each launch. Everything else must be reproducible.
    seen = set()
    comparable = []
    for name, example in data.items():
        for label, runs in example["items"].items():
            if len(runs) != 2:
                raise ValueError(f"Expected an incident and a repair for {name} / {label}")
            for index, run in enumerate(runs):
                value = uuid.UUID(run["id"])
                if str(value) != run["id"] or value.version != 4 or value in seen:
                    raise ValueError(f"Invalid or reused UUID for {name} / {label}")
                seen.add(value)
                comparable.append((name, example["services"], label, index, run["mask"], run["evidence"]))
    return comparable


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=HERE.parents[1],
                        help="checkout with the examples and a built target/release/nomarch")
    parser.add_argument("--record", action="store_true", help="replace the embedded data after verification")
    args = parser.parse_args()
    source = args.source.resolve()
    if not (source / "examples/use-cases/incidents.py").is_file() or not (source / "target/release/nomarch").is_file():
        parser.error("Build the server in a checkout with incidents.py, or pass --source PATH")
    sys.path.insert(0, str(source / "examples/use-cases"))
    before, recorded = PAGE.read_text(encoding="utf-8").split(START)
    raw, after = recorded.split(END, 1)
    data = record()
    fresh = normalized(data)
    if args.record:
        raw = json.dumps(data, indent=2, ensure_ascii=False).replace("<", r"\u003c")
        PAGE.write_text(before + START + raw + END + after, encoding="utf-8")
    if normalized(json.loads(raw)) != fresh:
        raise SystemExit("The recorded labels, service order, masks or evidence differ from the fresh runs.")
    print(f"Verified {len(fresh)} reports in {len(data)} incident and repair pairs.")


if __name__ == "__main__":
    main()
