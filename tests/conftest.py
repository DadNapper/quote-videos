import pytest

from daily_notes.config import Narrator, Settings
from daily_notes.media import MediaTools
from daily_notes.speech.mock import MockProvider
from daily_notes.speech.service import SpeechService
from daily_notes.storage.usage import UsageLedger

SAMPLE = (
    "You don't have to have everything figured out.\n\nSometimes, taking the next step is enough."
)


@pytest.fixture(scope="session")
def media():
    try:
        return MediaTools.locate(Settings(_env_file=None))
    except Exception:
        pytest.skip("FFmpeg is not installed")


@pytest.fixture
def narrator():
    return Narrator(voice_id="voice-1")


@pytest.fixture
def mock_speech(tmp_path):
    return SpeechService(MockProvider(), tmp_path / "cache", UsageLedger(tmp_path / "usage.db"))
