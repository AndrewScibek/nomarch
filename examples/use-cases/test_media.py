"""Check the final listener and analytics results, including misleading successes."""

from contextlib import redirect_stdout
from io import BytesIO, StringIO
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import call, patch
import wave

import podcast_mix
import repeated_hour


class HourlyImportTests(unittest.TestCase):
    def test_distinct_instants_survive_and_the_same_instant_has_one_key(self):
        stamps = [stamp for stamp, _ in repeated_hour.HOURS]
        local = [repeated_hour.hour_key(stamp, False) for stamp in stamps]
        self.assertEqual(local[0], local[1])
        utc = [repeated_hour.hour_key(stamp, True) for stamp in stamps]
        self.assertEqual(utc, [f"2025-11-02T{h}:00:00+00:00" for h in ("05", "06", "07")])
        self.assertEqual(repeated_hour.hour_key("2025-11-02T10:45:00+05:45", True), utc[0])
        with self.assertRaisesRegex(ValueError, "UTC offset"):
            repeated_hour.hour_key("2025-11-02T01:00:00", True)

    def test_verify_only_after_both_writes_even_when_counts_are_equal(self):
        for fixed in (False, True):
            hours = [(stamp, 5) for stamp, _ in repeated_hour.HOURS[:2]]
            with patch.object(repeated_hour, "HOURS", hours), patch.object(repeated_hour, "report") as send:
                rows = repeated_hour.exercise("local", fixed)
            first, second = (event for event, _ in rows.values())
            self.assertNotEqual(first, second)
            visible = [first, second] if fixed else [second]
            self.assertEqual(send.call_args_list, [
                call("local", "repeated-hour", "expected", [first, second]),
                call("local", "repeated-hour", "written", [first]),
                call("local", "repeated-hour", "written", [second]),
                *(call("local", "repeated-hour", "visible", [event]) for event in visible),
            ])
            for _, evidence in rows.values():
                self.assertIn(f"report total {10 if fixed else 5}", evidence)


def pcm(data, channels):
    with wave.open(BytesIO(data), "rb") as audio:
        assert (audio.getsampwidth(), audio.getnchannels(), audio.getframerate()) == (2, channels, 8000)
        return struct.unpack("<" + str(4000 * channels) + "h", audio.readframes(4000))


class PodcastTests(unittest.TestCase):
    def test_before_and_after_are_half_second_pcm_files(self):
        with TemporaryDirectory() as work, redirect_stdout(StringIO()):
            directory = Path(work) / "clips"
            podcast_mix.write_samples(directory)
            clips = {p.name: p.read_bytes() for p in directory.iterdir()}
            with self.assertRaises(FileExistsError):
                podcast_mix.write_samples(directory)
        self.assertEqual(len(clips), 4)
        stereo = pcm(clips["original-stereo.wav"], 2)
        left, right = stereo[::2], stereo[1::2]
        self.assertGreater(max(left), 4000)
        self.assertEqual(left, tuple(-v for v in right))
        self.assertFalse(any(pcm(clips["original-mono.wav"], 1)))
        fixed = pcm(clips["repaired-stereo.wav"], 2)
        self.assertEqual(fixed[::2], fixed[1::2])
        self.assertEqual(fixed[::2], left)
        self.assertEqual(pcm(clips["repaired-mono.wav"], 1), left)

    def test_valid_download_does_not_imply_a_mono_signal(self):
        for fixed in (False, True):
            with patch.object(podcast_mix, "report") as send:
                items = podcast_mix.exercise("local", fixed)
            theme, guest = (event for event, _ in items.values())
            downloads = [args[3] for args, _ in send.call_args_list if args[2] == "download-verified"]
            audible = [args[3] for args, _ in send.call_args_list if args[2] == "mono-signal"]
            self.assertEqual(downloads, [[theme], [guest]])
            self.assertEqual(audible, [[theme], [guest]] if fixed else [[theme]])

    def test_a_damaged_download_cannot_pass_either_probe(self):
        guest = podcast_mix.render("Guest", True)
        with self.assertRaisesRegex(ValueError, "Truncated"):
            podcast_mix.downmix(guest[:-2])
        with patch.object(podcast_mix, "report") as send, \
                patch.object(podcast_mix, "fetch", side_effect=[None, guest[:-2]]):
            podcast_mix.exercise("local", True)
        self.assertEqual([args[2] for args, _ in send.call_args_list], ["planned", "rendered", "rendered"])
