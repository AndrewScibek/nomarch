# The guest disappears in mono

[Incidents](README.md) · [Renderer and probe](../../examples/use-cases/podcast_mix.py) · [Configuration](../../examples/use-cases/incidents.json)

The intro plays. The guest segment downloads completely. Both stereo
channels have a signal, yet the player goes silent when it averages the
channels into mono. Which part of the release should the producer check?

```sh
cargo build --release --locked
python3 -B examples/use-cases/incidents.py podcast-mix
```

The [worker](../../examples/use-cases/podcast_mix.py) creates two
half-second WAV clips using synthetic tones. It serves both on loopback
and reads them back over HTTP. It checks the bytes, decodes the stereo
samples, then tests the mono mix. Nothing plays automatically.

![The original Guest clip's right channel mirrors the left, so the average is a flat line. After correction the mono signal follows the original left channel.](../diagrams/podcast-mix.svg)

## What the producer learns

| Clip | Left RMS | Right RMS | Mono RMS | Result |
| --- | ---: | ---: | ---: | --- |
| Theme | 2896 | 2896 | 2896 | Complete |
| Guest | 2896 | 2896 | 0 | `mono-signal` missing |

RMS means root mean square, a measure of signal level. The table uses
whole sample units across all 4,000 frames. The Guest clip has a known
wiring error in the test source. When the left sample is 2,000, the
right is −2,000. Their average is zero. The same cancellation happens
at every sample.

The Guest UUID reached `planned`, `rendered` and `download-verified`.
The mask ends in `0111`. Start with the mix and the probe that checked
it. Uploading the same file again would deliver the same silence.

## Try the repair

```sh
python3 -B examples/use-cases/incidents.py podcast-mix --fixed
```

The renderer corrects the polarity of the known reversed input. Guest
now has a mono RMS of 2896. The probe reports `mono-signal` and both
clips complete.

To inspect the actual files in a waveform editor, choose a new directory.
This optional command needs only Python.

```sh
python3 -B examples/use-cases/podcast_mix.py podcast-samples
```

Open `original-stereo.wav` alongside `original-mono.wav`, then compare
`repaired-stereo.wav` and `repaired-mono.wav`. The command refuses to
overwrite an existing directory. The [tests](../../examples/use-cases/test_media.py)
compare all 4,000 repaired mono samples with the original left channel.

## Where to put this check

Give each expected clip in a release its own UUID. Keep the clip name,
audio and source path with the production system. Only the UUID,
pipeline and checkpoint need to reach Nomarch.

The threshold of 512 is specific to these test tones. Real programs
contain pauses, music and intentional silence. Pick a segment where
you know what to expect, define an appropriate check for that segment
and inspect the source before changing any channel. This exercise tests
one playback mode. It cannot establish overall audio quality.
