"""Render synthetic stereo clips and check the signal after a mono downmix."""

import argparse
from io import BytesIO
import math
from pathlib import Path
import struct
import uuid
import wave

from loopback import download_server, fetch
from report import report


RATE = 8000
FRAMES = RATE // 2


def wav_bytes(channels, samples):
    data = BytesIO()
    with wave.open(data, "wb") as audio:
        audio.setparams((channels, 2, RATE, 0, "NONE", "uncompressed"))
        audio.writeframes(samples)
    return data.getvalue()


def render(clip, fixed):
    # Both inputs carry a test tone. The guest input has reversed polarity on the right.
    tone = 440 if clip == "Guest" else 320
    samples = bytearray()
    for i in range(FRAMES):
        left = round(4096 * math.sin(2 * math.pi * tone * i / RATE))
        right = -left if clip == "Guest" else left
        if fixed and clip == "Guest":
            right = -right  # Correct this known input only.
        samples.extend(struct.pack("<hh", left, right))
    return wav_bytes(2, samples)


def downmix(clip):
    with wave.open(BytesIO(clip), "rb") as audio:
        if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate(),
                audio.getnframes()) != (2, 2, RATE, FRAMES):
            raise ValueError("Expected one half-second stereo test clip")
        frames = audio.readframes(FRAMES)
    if len(frames) != FRAMES * 4:
        raise ValueError("Truncated test clip")
    left, right = zip(*struct.iter_unpack("<hh", frames))
    mono = [(a + b) // 2 for a, b in zip(left, right)]
    levels = [math.isqrt(sum(x * x for x in channel) // FRAMES) for channel in (left, right, mono)]
    return levels, wav_bytes(1, struct.pack(f"<{FRAMES}h", *mono))


def exercise(origin, fixed):
    """The podcast downloads intact. Why is the guest silent in mono?"""
    events = {name: str(uuid.uuid4()) for name in ("Theme", "Guest")}
    report(origin, "podcast-mix", "planned", list(events.values()))
    clips = {}
    for name, event in events.items():
        clips[name] = render(name, fixed)
        report(origin, "podcast-mix", "rendered", [event])
    evidence = {}
    with download_server(clips, {f"/{name}.wav": name for name in clips}, "audio/wav") as port:
        for name, event in events.items():
            body = fetch(port, f"/{name}.wav")
            if body != clips[name]:
                evidence[name] = (event, "download missing or changed")
                continue
            report(origin, "podcast-mix", "download-verified", [event])
            (left, right, mono), _ = downmix(body)
            if mono >= 512:  # Calibrated for this test tone.
                report(origin, "podcast-mix", "mono-signal", [event])
            evidence[name] = (event, f"RMS · left {left} · right {right} · mono {mono}")
    return evidence


def write_samples(directory):
    directory.mkdir()  # Only create files in a new directory.
    for version, fixed in (("original", False), ("repaired", True)):
        stereo = render("Guest", fixed)
        levels, mono = downmix(stereo)
        (directory / f"{version}-stereo.wav").write_bytes(stereo)
        (directory / f"{version}-mono.wav").write_bytes(mono)
        print(f"{version} · left, right, mono RMS {levels}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Write four half-second WAV files without playing audio.")
    parser.add_argument("directory", type=Path, help="a new directory for WAV files")
    options = parser.parse_args()
    try:
        write_samples(options.directory)
    except OSError as error:
        parser.error(str(error))
