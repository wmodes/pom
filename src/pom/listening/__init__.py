"""The listening module: turning what the room says into pieces the oracle can pick a hinge from."""
from pom.listening.audio_deck import AudioDeck
from pom.listening.capture_card_finder import CaptureCardFinder, CaptureCardFinderError
from pom.listening.transcription_pipeline import Take, TranscriptionPipeline, TranscriptionPipelineError
from pom.listening.mac_mic_deck import MacMicDeck
from pom.listening.mic_deck import MicDeck, MicDeckError
from pom.listening.microphone_gain_setter import MicrophoneGainSetter, MicrophoneGainSetterError
from pom.listening.rolling_cutter import RollingCutter, RollingCutterError
from pom.listening.take_cutter import Clip, TakeCutter, TakeCutterError, ClipLevel
from pom.listening.wav_deck import WavDeck, WavDeckError
from pom.listening.whisper_model_client import Segment, WhisperModelClient, WhisperModelClientError
from pom.listening.track_splitter import Tracks, TrackSplitter

__all__ = ["CaptureCardFinder", "CaptureCardFinderError", "Take", "TranscriptionPipeline", "TranscriptionPipelineError", "RollingCutter", "RollingCutterError", "AudioDeck", "MicDeck", "MicDeckError", "MicrophoneGainSetter", "MicrophoneGainSetterError", "MacMicDeck", "WavDeck", "WavDeckError", "Clip", "TakeCutter", "TakeCutterError", "ClipLevel", "Segment", "WhisperModelClient",
           "WhisperModelClientError", "Tracks", "TrackSplitter"]
