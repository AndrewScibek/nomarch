from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import call, patch

import catalog_change as catalog


class CatalogChangeTest(unittest.TestCase):
    def test_only_the_exact_revision_and_title_count_as_visible(self):
        with TemporaryDirectory() as work:
            path = Path(work) / "index.db"
            with closing(sqlite3.connect(path)) as writer, closing(sqlite3.connect(path)) as reader:
                writer.execute("CREATE TABLE listings (sku TEXT PRIMARY KEY, revision INTEGER, title TEXT)")
                for sku, revision, title, expected in (
                    ("mug", 41, "Blue", True),
                    ("mug", 42, "Teal", True),
                    ("mug", 41, "Blue", False),
                    ("mug", 42, "Blue", False),
                    ("cup", 41, "Blue", True),
                    ("mug", 42, "Teal", True),
                ):
                    change = catalog.Change("local", sku, revision, title)
                    self.assertEqual(catalog.index_and_check(writer, reader, change), expected)
                rows = reader.execute("SELECT * FROM listings ORDER BY sku").fetchall()
                self.assertEqual(rows, [("cup", 41, "Blue"), ("mug", 42, "Teal")])

    def test_two_confirmations_belong_to_the_newer_revision(self):
        url = "http://127.0.0.1:1"
        with patch.object(catalog, "report") as report:
            newer, older = catalog.exercise_catalog(url)
        self.assertNotEqual(older, newer)
        self.assertEqual(report.call_args_list, [
            call(url, "catalog-change", "published", [older, newer]),
            call(url, "catalog-change", "cache-invalidated", [older, newer]),
            call(url, "catalog-change", "analytics", [older, newer]),
            call(url, "catalog-change", "search-visible", [newer]),
            call(url, "catalog-change", "search-visible", [newer]),
        ])
