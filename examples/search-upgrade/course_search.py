"""Capture two versions of a tiny exact-title course search over loopback."""

import argparse
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
import sys
import unicodedata
from urllib.parse import parse_qs, urlencode, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "use-cases"))
from loopback import fetch, serve


COURSES = {"c": "C", "cpp": "C++", "csharp": "C#", "cv": "Résumé clinic",
           "py": "Python", "rs": "Rust"}

# The expected IDs come from the product's examples, independently of the index.
CASES = {
    "plus": ("C++", ["cpp"]),
    "accent": ("Resume clinic", ["cv"]),
    "recent": ("Rust", ["rs"]),
    "case": ("PYTHON", ["py"]),
    "empty": ("Watercolor", []),
}


def key(title, version):
    text = unicodedata.normalize("NFC", title).casefold()
    if version == "current":
        return text
    text = "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c))
    if version == "candidate":
        # This also collapses three programming languages into the same key.
        return "".join(c for c in text if c.isalnum() or c.isspace())
    return text


def build_index(version):
    index = {}
    for course, title in COURSES.items():
        if version != "fixed" and course == "rs":
            continue  # Both versions started with a snapshot taken before the Rust class.
        index.setdefault(key(title, version), []).append(course)
    return index


def capture(fixed=False):
    versions = {"current": "current", "candidate": "fixed" if fixed else "candidate"}
    indexes = {name: build_index(version) for name, version in versions.items()}

    class Search(BaseHTTPRequestHandler):
        timeout = 2

        def do_GET(self):
            route = urlsplit(self.path)
            side = route.path.removeprefix("/")
            query = parse_qs(route.query).get("q", [])
            if side not in versions or len(query) != 1:
                self.send_error(400)
                return
            results = indexes[side].get(key(query[0], versions[side]), [])
            body = json.dumps(results).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    snapshot = {"expected": {name: wanted for name, (_, wanted) in CASES.items()},
                "current": {}, "candidate": {}}
    with serve(Search) as port:
        for name, (query, _) in CASES.items():
            for side in versions:
                # Literal plus signs must travel as %2B in the query string.
                body = fetch(port, "/" + side + "?" + urlencode({"q": query}))
                if body is not None:
                    snapshot[side][name] = json.loads(body)
    return snapshot


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixed", action="store_true", help="keep punctuation and rebuild the index")
    print(json.dumps(capture(parser.parse_args().fixed), indent=2))
