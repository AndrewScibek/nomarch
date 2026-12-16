"""Find a Nomarch example by symptom or platform. Only prints instructions."""

import argparse
from dataclasses import dataclass
from pathlib import Path
import re
import sys
from typing import Tuple

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Route:
    mode: str
    needs: str
    command: str
    asset: str = ""

    def available(self, root):
        return not self.asset or (root / self.asset).is_file()


@dataclass(frozen=True)
class Example:
    name: str
    question: str
    evidence: str
    topics: str
    guide: str
    routes: Tuple[Route, ...]


def offline(path):
    return Route("offline", "Browser", "Open " + path, path)


def python(script):
    return Route("offline", "Python 3.9+", "python3 -B examples/" + script)


def terminal(script, sqlite=False):
    return Route("terminal", "Rust, Python 3.9+" + (" with SQLite" if sqlite else ""),
                 "cargo build --release --locked\npython3 -B examples/" + script)


def dashboard(target, extra=""):
    sqlite = " with SQLite" if target in ("demo", "incidents") else ""
    return Route("dashboard", f"Rust, Python 3.9+{sqlite}, Go 1.23+, Make" + extra, "make " + target)


def application(name, question, evidence, topics):
    sqlite = name in {"tenant-onboarding", "webhook-delivery", "catalog-change", "scheduled-backup"}
    return Example(name, question, evidence, topics, "docs/use-cases.md#" + name,
                   (terminal("use-cases/simulate.py " + name, sqlite), dashboard("demo")))


def incident(name, question, evidence, topics):
    return Example(name, question, evidence, topics, "docs/incidents/" + name + ".md",
                   (offline("docs/incidents/explore.html"),
                    terminal("use-cases/incidents.py " + name, sqlite=True), dashboard("incidents")))


EXAMPLES = (
    Example("duck-race", "Can a second sighting make up for a missed finish?",
            "Repeat the pond check-in. The missing service is still finish.",
            "first start retry duplicate optional", "README.md#see-it-happen",
            (terminal("use-cases/try_checks.py examples/duck-race/config.json --skip finish --repeat pond"),)),
    Example("check-builder", "What would Nomarch report if one worker skipped an ID?",
            "Try a retry or a missing step in 16 editable checks. Save a configuration.",
            "first start configuration design optional duplicate", "docs/check-builder/README.md",
            (offline("docs/check-builder/index.html"),)),
    Example("demo", "Which worker missed a check-in for this UUID?",
            "Open Demo examples for 15 investigations with generated data.",
            "first start dashboard ui overview", "ui/docs/use-cases.md",
            (Route("dashboard", "Go 1.23+", "(cd ui && go run . -demo)"),)),

    application("tenant-onboarding", "Why can't the new owner invite teammates?",
                "The welcome email arrived. The workspace still lacks owner-access.",
                "saas signup account role permissions email"),
    application("saas-export", "Why does June's download show May's data?",
                "HTTP 200 serves the wrong CSV. The downloadable check stays missing.",
                "saas reports object storage file"),
    application("webhook-delivery", "The broker accepted the webhook. Where is the ticket?",
                "A retry updates one ID. The other delivery lacks effect-committed.",
                "microservices queue help desk alerts redelivery duplicate"),
    application("catalog-change", "Did a late product edit replace the current title?",
                "Search keeps revision 42. The older revision misses search-visible.",
                "microservices fanout cache out of order events"),
    application("release-candidate", "The ZIP passed its checksum. Why is the page unstyled?",
                "A published package lacks its stylesheet. Check smoke-passed.",
                "ci cd artifact build registry deploy"),
    application("github-checks", "Rust passed. Did the Python suite report a pass?",
                "The simulated second workflow lacks python-passed. No runner needed.",
                "ci cd github actions jobs workflow"),
    application("k8s-rollout", "The Deployment is ready. Which build is serving traffic?",
                "The simulated rollout lacks route-verified. No cluster needed.",
                "kubernetes ci cd deploy version service"),
    application("scheduled-backup", "The database restored. Where are the attachments?",
                "The restore probe checks every referenced file. One backup fails.",
                "kubernetes cronjob jobs sqlite storage"),

    incident("meeting-moved", "Why did a rescheduled meeting send two reminders?",
             "Three reminders hide one missed meeting and one duplicate.",
             "saas calendar scheduling jobs"),
    incident("split-shipment", "The turntable arrived. Where are the speakers?",
             "A page boundary hides a carrier scan. Try one ID per box.",
             "microservices pagination shipping import deliveries"),
    incident("ci-shards", "Seven tests passed. Did the export suite run?",
             "Compare test IDs with the plan. Two jobs ran the same suite.",
             "github actions ci cd matrix shards workflow"),
    incident("config-reload", "Why are ready Pods still serving old settings?",
             "Separate a stale ConfigMap mount from a missed application reload.",
             "kubernetes replicas configuration deploy"),
    incident("repeated-hour", "Every import committed. Where did 14 radio plays go?",
             "Two distinct hours have the same local time. Only one survived the write.",
             "analytics daylight saving dst timezone data"),
    incident("podcast-mix", "The podcast downloaded. Why is the guest silent in mono?",
             "Two channels cancel out. Test the decoded WAV one clip at a time.",
             "media audio publishing"),
    Example("encore", "How did a different song take the lead after voting closed?",
            "Move the display time by 251 ms. Two counts arrive late. One is still missing.",
            "saas concert poll logs jsonl cutoff", "docs/encore/README.md",
            (offline("docs/encore/index.html"), python("encore/audit.py --wait-ms 251"),
             dashboard("encore"))),
    Example("room-change", "Why did one conference screen revert to the old room?",
            "An earlier response arrives last. Compare delivery with what stays on screen.",
            "saas race condition stale browser", "docs/incidents/room-change.md",
            (dashboard("room-change"),)),
    Example("search-upgrade", "Both search versions pass 3 of 5 probes. What broke?",
            "An accent fix changes exact C++ matches. Compare the two reports per query.",
            "saas ci cd regression migration gate", "docs/search-upgrade.md",
            (terminal("search-upgrade/replay.py"), dashboard("search-upgrade"))),
    Example("announcements", "Why did only one team get the release notes in chat?",
            "A duplicate check skips a second subscriber. Compare three delivery rules.",
            "saas microservices fanout optional notification", "docs/announcements.md",
            (Route("terminal", "Rust, Python 3.9+, Make, Node.js 20+, Go 1.23+", "make announcements"),)),
    Example("release-path", "Where did each attempt to ship v42 stop?",
            "Trace four UUIDs through GitHub Actions, packaging and the Kubernetes route.",
            "ci cd deploy workflow", "docs/release-path.md",
            (terminal("use-cases/release_path.py"),
             Route("dashboard", "Rust, Python 3.9+, Go 1.23+, Make",
                   "make build\npython3 -B ui/checks/release.py --keep-open"))),
    Example("preview-cleanup", "Cleanup passed. Where is the reopened PR's preview?",
            "Five jobs succeeded. Only three namespace checks passed. The saved audit exits 2 for an unknown state.",
            "github actions kubernetes ci cd pull request preview environment", "docs/preview-cleanup.md",
            (python("preview-cleanup/audit.py examples/preview-cleanup/plan.json examples/preview-cleanup/responses.json"),
             dashboard("preview-cleanup"))),
    Example("bike-map", "Four Jobs succeeded. Why is the bike map stale?",
            "Four Jobs covered only three scheduled times. Only two maps are fresh.",
            "kubernetes cronjob schedules", "docs/bike-map.md",
            (python("bike-map/audit.py examples/bike-map/plan.json examples/bike-map/jobs.json"),
             terminal("bike-map/run.py"))),
    Example("grafana-demo", "Why are three alerts still firing after a good release?",
            "Follow the failed attempts from Grafana to the dashboard and compare the working one.",
            "prometheus monitoring ci cd github actions kubernetes", "docs/grafana-demo.md",
            (dashboard("grafana-demo", ", Grafana, Prometheus"),)),
    Example("outbox", "How can a sender restart without opening another ticket?",
            "Save pending check-ins with the ticket, then retry after a restart.",
            "microservices webhook sqlite queue duplicate", "docs/outbox.md",
            (terminal("use-cases/outbox.py", sqlite=True),)),
    Example("routing", "Why do two Pods each report half of one signup?",
            "Compare two tracker logs, then group the same UUIDs by destination.",
            "kubernetes microservices saas service load balancing sharding", "docs/routing.md",
            (terminal("use-cases/routing.py"),
             Route("dashboard", "Rust, Python 3.9+ with SQLite, Go 1.23+, Make",
                   "make build\npython3 -B ui/checks/two_instances.py --keep-open"))),
    Example("batching", "How long does a quiet webhook wait for a batch to fill?",
            "Compare full batches with alerts that wait for the 10 ms timer.",
            "microservices latency performance batches", "docs/batching.md",
            (terminal("use-cases/batching.py"),)),
    Example("capacity", "Why does an empty queue return HTTP 503?",
            "Four completed IDs fill the rollout window. A retry still fits.",
            "kubernetes limits rejection backpressure memory", "docs/capacity.md",
            (terminal("use-cases/capacity.py"),)),
)


def words(text):
    # Keep the language name from the course search example intact.
    text = text.lower().replace("c++", "cplusplus").replace("c#", "csharp")
    text = re.sub(r"\b(?:gha|github[- ]actions)\b", "github actions", text)
    text = re.sub(r"\bk8s\b", "kubernetes", text)
    text = re.sub(r"\bcicd\b", "ci cd", text)
    text = re.sub(r"\bretries\b", "retry", text)
    return set(re.findall("[a-z0-9]+", text))


def includes(available, term):
    if len(term) < 2:
        return term in available
    return any(word.startswith(term) or word + "s" == term for word in available)


def matches(query, mode=None):
    terms = words(query)
    if query.strip() and not terms:
        return
    exact = [item for item in EXAMPLES if item.name == query.strip().lower()]
    for item in exact or EXAMPLES:
        available = words(" ".join((item.name, item.question, item.evidence, item.topics)))
        if not all(includes(available, term) for term in terms):
            continue
        options = [route for route in item.routes if not mode or mode == route.mode]
        if options:
            yield item, options


def show_route(route):
    print(f"  {route.needs}")
    for line in route.command.splitlines():
        print(f"    {line}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("words", nargs="*", help="match all words, for example gha or k8s rollout")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--no-build", action="store_const", const="offline", dest="mode",
                       help="show local HTML and Python-only options")
    group.add_argument("--dashboard", action="store_const", const="dashboard", dest="mode",
                       help="show examples with Nomarch UI")
    args = parser.parse_args()
    listed = [(item, [r for r in routes if r.available(ROOT)])
              for item, routes in matches(" ".join(args.words), args.mode)]
    results = [(item, routes) for item, routes in listed if routes]
    if not results:
        if listed:
            print("The offline page is missing from this checkout. Use a copy with docs included.", file=sys.stderr)
        else:
            print("No matches. Try fewer words or list every example with make examples.", file=sys.stderr)
        sys.exit(1)
    if not args.words and not args.mode:
        print("Nomarch examples\n")
        for item, _ in results:
            print(f"  {item.name:19} {item.question}")
        print("\nFor commands and expected results, use a name or search by topic.")
        print("  python3 -B examples/find.py k8s")
        print("  python3 -B examples/find.py --no-build gha")
        print("  python3 -B examples/find.py --dashboard")
        return

    print("These paths start at the repository root.")
    if any(r.mode == "dashboard" for _, routes in results for r in routes):
        print("Press Ctrl+C to stop a dashboard.")
    if args.mode and not args.words:
        # One dashboard command covers all eight applications.
        groups = {}
        for item, routes in results:
            for route in routes:
                groups.setdefault(route, []).append(item)
        for route, items in groups.items():
            print()
            show_route(route)
            for item in items:
                print(f"    {item.name:19} {item.question}")
                if len(items) == 1:
                    print(f"    {item.evidence}")
        return

    for item, routes in results:
        print(f"\n{item.name}   {item.question}")
        print(f"  {item.evidence}")
        if (ROOT / item.guide.split("#")[0]).is_file():
            print(f"  Guide   {item.guide}")
        for route in routes:
            show_route(route)


if __name__ == "__main__":
    main()
