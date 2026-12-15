"""A customer requests two CSV exports. Run via simulate.py saas-export."""

from hashlib import sha256
import uuid

from loopback import download_server, fetch
from report import report


def matches(port, path, expected):
    data = fetch(port, path)
    return data is not None and sha256(data).digest() == expected


def exercise_export(base_url):
    def check_in(service, attempt):
        report(base_url, "saas-export", service, [attempt])

    first, second = str(uuid.uuid4()), str(uuid.uuid4())
    expected, objects, links = {}, {}, {}
    for attempt, month, seats in ((first, "May", 12), (second, "June", 15)):
        check_in("accepted", attempt)
        data = f"month,seats\n{month},{seats}\n".encode()
        expected[attempt] = sha256(data).digest()
        check_in("rendered", attempt)
        objects[attempt] = data
        check_in("stored", attempt)

        # The customer receives both links, but a stale lookup points
        # June's link at the May object. Both downloads return HTTP 200.
        links[f"/exports/{attempt}"] = first
        check_in("notified", attempt)

    with download_server(objects, links, "text/csv") as port:
        # The May probe retries once. Only a verified download gets credit.
        for attempt in (first, first, second):
            if matches(port, f"/exports/{attempt}", expected[attempt]):
                check_in("downloadable", attempt)
    return first, second
