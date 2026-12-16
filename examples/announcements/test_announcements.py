"""Keep the planner, delivery evidence and three policy comparisons in agreement."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import uuid

from run import check, messages, outcomes, schedule


class AnnouncementTests(unittest.TestCase):
    def test_one_attempt_per_workspace_and_publication(self):
        first, second = schedule(), schedule()
        self.assertEqual(len({uuid.UUID(job["id"]) for job in first + second}), 6)
        self.assertEqual({job["release"] for job in first}, {"r42"})
        routes = [(job["workspace"], job["chat"], job["pipelines"][-1]) for job in first]
        self.assertEqual(routes, [("Alder", False, "inbox-only"), ("Birch", True, "inbox-chat"),
                                  ("Cedar", True, "inbox-chat")])

    def test_correcting_the_worker_clears_only_the_real_miss(self):
        jobs = schedule()
        for count in (1, 2):
            sent = {job["id"] for job in jobs[1:1 + count]}
            rows = list(outcomes(jobs, sent))
            self.assertEqual(len(rows), 9)
            misses = [(job["workspace"], pipe) for job, pipe, ok, _ in rows if not ok]
            self.assertEqual(misses, [("Alder", "always-chat")] +
                             ([("Cedar", "always-chat"), ("Cedar", "inbox-chat")] if count == 1 else []))
            optional = [mask for _, pipe, _, mask in rows if pipe == "optional-chat"]
            self.assertEqual(optional, [3, 3, 3])

    def test_two_chat_rows_cannot_pass_if_both_belong_to_birch(self):
        _, birch, cedar = schedule()
        row = {field: birch[field] for field in ("id", "workspace", "release")}
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            path = directory / "chat.jsonl"
            for second in (row, dict(row, id=cedar["id"]), dict(row, workspace="Cedar")):
                path.write_text(json.dumps(row) + "\n" + json.dumps(second) + "\n")
                with self.assertRaisesRegex(RuntimeError, "Unexpected chat"):
                    messages(directory, "chat", [birch, cedar])

    def test_reports_must_match_uuid_mask_missing_service_and_count(self):
        _, _, cedar = schedule()
        rows = [(cedar, "inbox-chat", False, 3)]
        line = (f'server event id {cedar["id"]} did not complete pipeline "inbox-chat" : '
                '0b00000000000000000000000000000011 missing ["chat"]\n')
        with TemporaryDirectory() as tmp:
            log = Path(tmp) / "nomarch.log"
            log.write_text(line)
            check(log, rows, False)
            for invalid in ("", line * 2, line.replace(cedar["id"], str(uuid.uuid4())),
                            line.replace('["chat"]', '["inbox"]'), line.replace("011 ", "111 ")):
                log.write_text(invalid)
                with self.assertRaises(RuntimeError):
                    check(log, rows, False)


if __name__ == "__main__":
    unittest.main()
