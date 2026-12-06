"""AudioDeck: what the listening side needs from anywhere sound comes from.

The TranscriptionPipeline does not care whether the sound is a microphone or a recording. It needs only an object that hands out
audio in frames and can be closed. The Printer uses a MicDeck; a WavDeck replays a recording, for tests and for
trying a change on a meeting we already have.

A frame is `audio_format.FRAME_BYTES` bytes (30 ms of 16 kHz mono 16-bit sound). `frames()` yields frames until the
sound ends: a recording runs out, or the microphone stops. It is meant to be iterated once. A deck that could not
start (a missing file, no microphone) yields nothing and says why in the log; it never raises.
"""
from typing import Iterator, Protocol


class AudioDeck(Protocol):
    """Anything that gives out audio frames."""

    def frames(self) -> Iterator[bytes]:
        """Yields frames of `audio_format.FRAME_BYTES` bytes, in order, until the sound ends."""

    def close(self) -> None:
        """Lets go of the microphone or the file. Safe to call more than once."""
