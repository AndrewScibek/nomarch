"""Check published ZIPs for a static site. Run via simulate.py release-candidate."""

from hashlib import sha256
from io import BytesIO
import uuid
from zipfile import BadZipFile, ZIP_STORED, ZipFile

from report import report


def page(version):
    return f'<link rel="stylesheet" href="site.css"><h1>{version}</h1>'.encode()


def package(version, include_styles):
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        archive.writestr("index.html", page(version))
        if include_styles:
            archive.writestr("site.css", "body { color: navy }")
    return data.getvalue()


def smoke(data, expected_digest, version):
    # Inspect the exact bytes retrieved from the example registry.
    if sha256(data).digest() != expected_digest:
        return False
    try:
        with ZipFile(BytesIO(data)) as archive:
            # The example publishes two uncompressed files. Match the whole
            # page so a stale version in an HTML comment cannot satisfy it.
            if sorted(archive.namelist()) != ["index.html", "site.css"]:
                return False
            if any(entry.compress_type != ZIP_STORED for entry in archive.infolist()):
                return False
            return archive.read("index.html") == page(version) and bool(archive.read("site.css").strip())
    except (BadZipFile, RuntimeError):
        return False


def exercise_release(base_url):
    def check_in(service, attempt):
        report(base_url, "release-candidate", service, [attempt])

    first, second = str(uuid.uuid4()), str(uuid.uuid4())
    builds, registry = {}, {}
    for attempt, version in ((first, "v41"), (second, "v42")):
        data = package(version, include_styles=attempt == first)
        builds[attempt] = (sha256(data).digest(), version)
        check_in("built", attempt)
        # Model successful signing by CI. This example does not handle keys.
        check_in("signed", attempt)
        registry[version] = data
        check_in("published", attempt)

    # Both artifacts match their own digests. Only v41 contains the CSS.
    for attempt in (first, first, second):
        digest, version = builds[attempt]
        if smoke(registry[version], digest, version):
            check_in("smoke-passed", attempt)
    return first, second
