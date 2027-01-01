"""The few YouTube Data API calls that publishing needs.

Docs: https://developers.google.com/youtube/v3/guides/using_resumable_upload_protocol
"""

from __future__ import annotations

import random
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from ..errors import YouTubeError

BASE_URL = "https://www.googleapis.com"

_HELP = {
    "accessNotConfigured": "The YouTube Data API is not switched on for your Google project. "
    "Enable it at https://console.cloud.google.com/apis/library/youtube.googleapis.com, wait a few "
    "minutes and try again.",
    "quotaExceeded": "Today's YouTube API allowance is used up. Try again tomorrow.",
    "uploadLimitExceeded": "This channel has reached YouTube's upload limit. Try again tomorrow.",
    "youtubeSignupRequired": "This Google account has no YouTube channel. Sign in with another.",
}


class SessionExpired(YouTubeError):
    """An unfinished upload can no longer be continued, or asked whether it finished."""


class UploadLimit(YouTubeError):
    """No more uploads today. The rest can wait for tomorrow."""


class Refused(YouTubeError):
    """The channel or the sign-in lacks a permission."""


@dataclass(frozen=True)
class Channel:
    id: str
    title: str


class YouTube:
    def __init__(
        self,
        access_token: str,
        *,
        client: httpx.Client | None = None,
        attempts: int = 5,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self._http = client or httpx.Client(
            base_url=BASE_URL, timeout=httpx.Timeout(300, connect=15)
        )
        self._headers = {"Authorization": f"Bearer {access_token}"}
        self._attempts = attempts
        self._sleep = sleep

    def channel(self) -> Channel:
        """Where videos will go."""
        query = {"part": "snippet", "mine": "true"}
        found = self._request("GET", "/youtube/v3/channels", params=query).json().get("items")
        if not found:
            raise YouTubeError(_HELP["youtubeSignupRequired"])
        return Channel(found[0]["id"], found[0]["snippet"]["title"])

    def start_upload(self, size: int, body: dict[str, Any]) -> str:
        """Register the video's details. Nothing appears on the channel until the file is sent."""
        response = self._request(
            "POST",
            "/upload/youtube/v3/videos",
            params={"uploadType": "resumable", "part": ",".join(body)},
            headers={"X-Upload-Content-Length": str(size), "X-Upload-Content-Type": "video/mp4"},
            json=body,
        )
        if not (session := response.headers.get("location")):
            raise YouTubeError("YouTube did not open an upload. Try again.")
        return session

    def unfinished(self, session: str, size: int) -> dict[str, Any] | None:
        """The video, if an earlier upload did finish; None if part of it is still missing."""
        response = self._request("PUT", session, headers={"Content-Range": f"bytes */{size}"})
        return None if response.status_code == 308 else response.json()

    def send_file(self, session: str, path: Path) -> dict[str, Any]:
        """Send what YouTube does not have yet. Returns the new video."""
        data = path.read_bytes()
        for _ in range(self._attempts):
            # Asking first makes every round safe, whatever happened to the one before.
            response = self._request(
                "PUT", session, headers={"Content-Range": f"bytes */{len(data)}"}
            )
            if response.status_code == 308:
                received = re.fullmatch(r"bytes=0-(\d+)", response.headers.get("range", ""))
                first = int(received[1]) + 1 if received else 0
                where = f"bytes {first}-{len(data) - 1}/{len(data)}"
                response = self._request(
                    "PUT",
                    session,
                    headers={"Content-Range": where, "Content-Type": "video/mp4"},
                    content=data[first:],
                    attempts=1,
                )
            if response.status_code in (200, 201):
                return response.json()
            self._sleep(2 + random.random())
        raise YouTubeError(
            "The upload was interrupted. Run the same command again to continue where it stopped."
        )

    def processing(self, video_id: str) -> str:
        """'processing', 'succeeded', 'failed' or 'terminated'."""
        query = {"part": "processingDetails", "id": video_id}
        found = self._request("GET", "/youtube/v3/videos", params=query).json().get("items")
        return found[0]["processingDetails"]["processingStatus"] if found else "processing"

    def set_thumbnail(self, video_id: str, jpeg: bytes) -> None:
        self._request(
            "POST",
            "/upload/youtube/v3/thumbnails/set",
            params={"videoId": video_id},
            headers={"Content-Type": "image/jpeg"},
            content=jpeg,
        )

    def _request(
        self, method: str, url: str, *, headers: dict | None = None, attempts: int = 0, **kwargs
    ) -> httpx.Response:
        """Send a request that is safe to repeat.

        With attempts=1 a broken connection or a server error comes back as a 503 reply, so that
        the caller can find out how far it got.
        """
        attempts = attempts or self._attempts
        for attempt in range(1, attempts + 1):
            try:
                response = self._http.request(
                    method, url, headers=self._headers | (headers or {}), **kwargs
                )
            except httpx.TransportError as error:
                response, problem = httpx.Response(503), type(error).__name__
            else:
                problem = f"HTTP {response.status_code}"
            if response.is_success or response.status_code == 308:
                return response
            if response.status_code < 500:
                raise _error_from(response, session=url.startswith("http"))
            if attempt < attempts:
                self._sleep(min(2.0**attempt, 30) + random.random())
        if attempts == 1:
            return response
        raise YouTubeError(f"YouTube is not answering ({problem}). Try again later.")


def _error_from(response: httpx.Response, *, session: bool) -> YouTubeError:
    if session and response.status_code in (404, 410):
        return SessionExpired("The unfinished upload has expired.")
    try:
        error = response.json()["error"]
        reason, message = error["errors"][0]["reason"], error["message"]
    except (ValueError, KeyError, IndexError, TypeError):
        reason, message = "", f"HTTP {response.status_code}"
    kind = YouTubeError
    if reason in ("uploadLimitExceeded", "quotaExceeded"):
        kind = UploadLimit
    elif reason == "forbidden":
        kind = Refused
    return kind(_HELP.get(reason) or f"YouTube refused the request: {message}")
