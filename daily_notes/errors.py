"""Errors whose message is written for the person running the app."""


class DailyNotesError(Exception):
    """Base for expected failures. str(error) must be safe and useful to show a user."""


class ConfigError(DailyNotesError):
    pass


class MessageError(DailyNotesError):
    """The submitted text cannot be used as it is."""


class LayoutError(DailyNotesError):
    """The text cannot be displayed clearly with the chosen template."""


class SpeechError(DailyNotesError):
    def __init__(self, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


class BudgetError(DailyNotesError):
    pass


class AlignmentError(DailyNotesError):
    pass


class MediaError(DailyNotesError):
    """ffmpeg or ffprobe failed."""


class YouTubeError(DailyNotesError):
    """Sign-in, upload or another YouTube request failed."""
