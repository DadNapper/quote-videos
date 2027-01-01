"""Publishing to YouTube. No network: Google's replies are simulated."""

import io
import json
import re
import stat
import threading
from datetime import UTC, date, datetime
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from PIL import Image
from test_calendar import calendar, original, verse

from daily_notes import cli, config
from daily_notes.content.calendar import load_calendar, with_approval
from daily_notes.content.message import parse_message
from daily_notes.errors import ConfigError, YouTubeError
from daily_notes.pipeline import manifest_path
from daily_notes.storage.uploads import UploadLedger
from daily_notes.validation.checks import Report
from daily_notes.youtube import automatic
from daily_notes.youtube import publish as publishing
from daily_notes.youtube.auth import SCOPES, GoogleSignIn
from daily_notes.youtube.client import YouTube
from daily_notes.youtube.publish import (
    YouTubeOptions,
    add_thumbnail,
    as_planned,
    load_youtube_options,
    make_plan,
    publish,
)

DAY = date(2027, 1, 1)
FILE = bytes(range(256)) * 40
CHANNEL_ID = "UC" + "a" * 22
OPTIONS = YouTubeOptions(channel_id=CHANNEL_ID, made_for_kids=False, ai_disclosure=True)
BEFORE, AFTER = datetime(2027, 1, 1, 17, 59, tzinfo=UTC), datetime(2027, 1, 1, 18, 1, tzinfo=UTC)


def refusal(reason):
    error = {"message": "Raw text", "errors": [{"reason": reason}]}
    return httpx.Response(403, json={"error": error})


class FakeYouTube:
    """Follows the documented upload protocol, and can lose the connection part of the way."""

    def __init__(self):
        self.videos, self.sessions, self.thumbnails = [], {}, {}
        self.cut_after = None  # bytes to keep before the connection drops
        self.lose_reply = False
        self.expired = False
        self.states = ["processing", "succeeded"]
        self.channel_id = CHANNEL_ID
        self.daily_limit = 100
        self.thumbnails_allowed = True

    def client(self):
        transport = httpx.MockTransport(self.handle)
        http = httpx.Client(transport=transport, base_url="https://www.googleapis.com")
        return YouTube("token", client=http, sleep=lambda _: None)

    def handle(self, request):
        assert request.headers["authorization"] == "Bearer token"
        path = request.url.path
        if path == "/upload/youtube/v3/videos":
            if len(self.videos) >= self.daily_limit:
                return refusal("uploadLimitExceeded")
            session = f"https://www.googleapis.com/session/{len(self.sessions)}"
            body = json.loads(request.content)
            assert request.url.params["part"] == ",".join(body)
            size = int(request.headers["x-upload-content-length"])
            self.sessions[session] = {"body": body, "size": size, "got": b"", "video": None}
            return httpx.Response(200, headers={"location": session})
        if path.startswith("/session/"):
            return self.receive(request, self.sessions[str(request.url)])
        if path == "/youtube/v3/channels":
            item = {"id": self.channel_id, "snippet": {"title": "My Channel"}}
            return httpx.Response(200, json={"items": [item]})
        if path == "/youtube/v3/videos":
            state = self.states.pop(0) if len(self.states) > 1 else self.states[0]
            item = {"processingDetails": {"processingStatus": state}}
            return httpx.Response(200, json={"items": [item]})
        if path == "/upload/youtube/v3/thumbnails/set":
            if not self.thumbnails_allowed:
                return refusal("forbidden")
            self.thumbnails[request.url.params["videoId"]] = request.content
            return httpx.Response(200, json={})
        raise AssertionError(path)

    def receive(self, request, session):
        if self.expired:
            return httpx.Response(404)
        where = request.headers["content-range"]
        assert where.endswith(f"/{session['size']}")
        if found := re.match(r"bytes (\d+)-(\d+)/", where):
            assert int(found[1]) == len(session["got"])
            assert len(request.content) == int(found[2]) - int(found[1]) + 1
            if self.cut_after is not None:
                session["got"] += request.content[: self.cut_after]
                self.cut_after = None
                raise httpx.WriteError("lost")
            session["got"] += request.content
        else:
            assert request.headers["content-length"] == "0"
        if len(session["got"]) < session["size"]:
            got = len(session["got"])
            return httpx.Response(308, headers={"range": f"bytes=0-{got - 1}"} if got else {})
        if not session["video"]:
            session["video"] = {"id": f"v{len(self.videos)}", "status": session["body"]["status"]}
            self.videos.append(session)
            if self.lose_reply:
                self.lose_reply = False
                raise httpx.ReadError("lost")
        return httpx.Response(201, json=session["video"])


@pytest.fixture
def server():
    return FakeYouTube()


@pytest.fixture
def ledger(tmp_path):
    return UploadLedger(tmp_path / "notes.db")


def made_from(entry):
    """What the renderer records about a video."""
    message = parse_message(entry.message)
    pages = [{} for _ in message.pages()]
    return {
        "publishable": True,
        "message": message.text,
        "pages": pages,
        "template": "sticky-note",
    }


def report(passed):
    return Report([("audible", passed, "-20 dB RMS")])


@pytest.fixture
def plan_for(tmp_path, monkeypatch):
    """Plans for a day whose video exists. The video itself is checked in test_video.py."""
    monkeypatch.setattr(publishing, "validate_video", lambda *_: report(True))
    monkeypatch.setattr(publishing, "_thumbnail", lambda *_: b"picture")  # drawing takes a second

    def make(entry=None, *, file=FILE, manifest=None, now=AFTER, **options):
        entry = entry or original()
        video = tmp_path / "day.mp4"
        video.write_bytes(file)
        record = made_from(entry)
        manifest_path(video).write_text(json.dumps(record | (manifest or {})), "utf-8")
        return make_plan(entry, calendar(entry), OPTIONS, None, video, now=now, **options)

    return make


def test_before_its_time_a_video_is_scheduled(plan_for):
    status = plan_for(now=BEFORE).body["status"]
    assert status["privacyStatus"] == "private"
    assert status["publishAt"] == "2027-01-01T18:00:00Z"  # 10:00 in Los Angeles
    assert status["containsSyntheticMedia"] is True
    assert status["selfDeclaredMadeForKids"] is False


def test_after_its_time_a_video_is_public_at_once_and_says_so(plan_for):
    plan = plan_for()
    assert plan.body["status"]["privacyStatus"] == "public"
    assert "publishAt" not in plan.body["status"]
    assert "everyone can see it" in plan.when


@pytest.mark.parametrize("now", [BEFORE, AFTER])
def test_private_is_never_scheduled(plan_for, now):
    status = plan_for(now=now, private=True).body["status"]
    assert status["privacyStatus"] == "private"
    assert "publishAt" not in status


@pytest.mark.parametrize(
    ("entry", "manifest", "problem"),
    [
        (original(approval="rejected"), {}, "rejected"),
        (verse(verified=False), {}, "not been verified"),
        (original(), {"publishable": False}, "placeholder sound"),
        (original(), {"message": "Older words."}, "has changed"),
    ],
)
def test_unfit_videos_are_refused(plan_for, entry, manifest, problem):
    with pytest.raises(YouTubeError, match=problem):
        plan_for(entry, manifest=manifest)


def test_a_quotation_on_two_pages_is_accepted_until_its_pages_change(plan_for):
    assert plan_for(verse()).video.exists()
    with pytest.raises(YouTubeError, match="has changed"):
        plan_for(verse(), manifest={"pages": [{}]})


def test_a_damaged_video_is_refused(plan_for, monkeypatch):
    monkeypatch.setattr(publishing, "validate_video", lambda *_: report(False))
    with pytest.raises(YouTubeError, match="audible"):
        plan_for()


def test_upload_sends_the_file_and_is_recorded(plan_for, server, ledger):
    plan = plan_for()
    video = publish(plan, server.client(), ledger)
    assert server.videos[0]["got"] == FILE
    assert server.videos[0]["body"] == plan.body
    assert ledger.get(DAY).video_id == video["id"]
    assert as_planned(plan, video)


@pytest.mark.parametrize("cut", [0, 1, 5000])
def test_a_lost_connection_continues_where_it_stopped(plan_for, server, ledger, cut):
    server.cut_after = cut
    publish(plan_for(), server.client(), ledger)
    assert [v["got"] for v in server.videos] == [FILE]


def test_a_lost_reply_does_not_upload_twice(plan_for, server, ledger):
    server.lose_reply = True
    assert publish(plan_for(), server.client(), ledger)["id"] == "v0"
    assert len(server.videos) == len(server.sessions) == 1


def interrupt(plan, server, ledger):
    """As if the computer went to sleep after YouTube had the file but before it was noted."""
    publish(plan, server.client(), ledger)
    upload = ledger.get(DAY)
    ledger.start(DAY, upload.fingerprint, upload.session, upload.size)


def test_the_next_run_finds_an_upload_that_had_finished(plan_for, server, ledger):
    interrupt(plan_for(), server, ledger)
    assert publish(plan_for(), server.client(), ledger)["id"] == "v0"
    assert len(server.videos) == 1


def test_a_new_render_does_not_hide_an_upload_that_had_finished(plan_for, server, ledger):
    interrupt(plan_for(), server, ledger)
    assert publish(plan_for(file=FILE + b"new"), server.client(), ledger)["id"] == "v0"
    assert len(server.videos) == 1


def test_a_new_render_replaces_an_unfinished_upload(plan_for, server, ledger):
    plan = plan_for()
    session = server.client().start_upload(len(FILE), plan.body)
    ledger.start(DAY, plan.fingerprint, session, len(FILE))
    publish(plan_for(file=FILE + b"new"), server.client(), ledger)
    assert [v["got"] for v in server.videos] == [FILE + b"new"]


def test_an_expired_upload_asks_the_owner_to_look(plan_for, server, ledger):
    interrupt(plan_for(), server, ledger)
    server.expired = True
    with pytest.raises(YouTubeError, match="--again"):
        publish(plan_for(), server.client(), ledger)
    server.expired = False
    publish(plan_for(), server.client(), ledger, again=True)
    assert len(server.videos) == 2


def test_a_changed_visibility_is_noticed(plan_for):
    plan = plan_for(now=BEFORE)
    same = {"privacyStatus": "private", "publishAt": "2027-01-01T18:00:00.000Z"}
    assert as_planned(plan, {"status": same})
    assert not as_planned(plan, {"status": {"privacyStatus": "private"}})
    assert not as_planned(plan_for(), {"status": {"privacyStatus": "private"}})


def test_the_thumbnail_waits_for_processing(plan_for, server, ledger):
    plan = plan_for()
    video = publish(plan, server.client(), ledger)
    add_thumbnail(plan, video["id"], server.client(), ledger, sleep=lambda _: None)
    assert server.thumbnails == {video["id"]: b"picture"}
    assert ledger.get(DAY).thumbnail


def test_the_thumbnail_is_the_finished_first_page():
    with Image.open(io.BytesIO(publishing._thumbnail(verse(), "sticky-note"))) as picture:
        assert (picture.format, picture.size) == ("JPEG", (1080, 1920))


def test_google_problems_are_explained():
    def reply(reason):
        transport = httpx.MockTransport(lambda _: refusal(reason))
        http = httpx.Client(transport=transport, base_url="https://x")
        return YouTube("token", client=http, sleep=lambda _: None)

    with pytest.raises(YouTubeError, match="not switched on"):
        reply("accessNotConfigured").channel()
    with pytest.raises(YouTubeError, match="Raw text"):
        reply("somethingNew").channel()


def test_the_shipped_options_are_valid():
    assert load_youtube_options().made_for_kids is False


# --- the command ---


@pytest.fixture
def command(plan_for, server, ledger, tmp_path, monkeypatch):
    plan = plan_for()
    monkeypatch.setattr(config, "ROOT", tmp_path)
    settings = type("S", (), {"data_dir": tmp_path, "output_dir": tmp_path, "ffmpeg_dir": None})()
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    monkeypatch.setattr(cli, "load_calendar", lambda _: calendar(plan.entry))
    monkeypatch.setattr(cli, "load_youtube_options", lambda: OPTIONS)
    monkeypatch.setattr(cli, "make_plan", lambda *_, **__: plan)
    monkeypatch.setattr(cli.MediaTools, "locate", lambda _: None)
    monkeypatch.setattr(cli.GoogleSignIn, "access_token", lambda _: "token")
    monkeypatch.setattr(cli, "YouTube", lambda _: server.client())
    monkeypatch.setattr(publishing.time, "sleep", lambda _: None)
    server.states = ["succeeded"]

    def run(*args, answer=""):
        def reply(question):
            assert "'My Channel'" in question  # the last chance to notice a wrong channel
            return answer

        monkeypatch.setattr("builtins.input", reply)
        return cli.main(["youtube", "publish", str(DAY), *args])

    return run


@pytest.mark.parametrize("answer", ["", "n", "maybe"])
def test_nothing_is_uploaded_without_a_yes(command, server, answer, capsys):
    assert command(answer=answer) == 0
    assert not server.sessions
    assert "My Channel" in capsys.readouterr().out


def test_dry_run_never_contacts_youtube(command, server, monkeypatch):
    monkeypatch.setattr(cli, "YouTube", None)
    assert command("--dry-run", answer="y") == 0
    assert not server.sessions


def test_a_day_is_published_once(command, server, capsys):
    assert command(answer="y") == 0
    assert command(answer="y") == 0
    assert len(server.videos) == len(server.thumbnails) == 1
    assert "already on YouTube" in capsys.readouterr().out


def test_retrying_a_thumbnail_does_not_suggest_a_second_upload(command, server, capsys):
    server.states = ["failed"]
    assert command("--again", answer="y") == 0
    out = capsys.readouterr().out
    assert f"To retry: daily-notes youtube publish {DAY}\n" in out
    server.states = ["succeeded"]
    assert command() == 0
    assert len(server.videos) == len(server.thumbnails) == 1


def test_the_wrong_channel_is_refused(command, server, capsys):
    server.channel_id = "UC" + "b" * 22
    assert command(answer="y") == 1
    assert not server.sessions
    assert "not the one in config/youtube.yaml" in capsys.readouterr().err


def test_two_uploads_never_run_together(command, server, tmp_path, capsys):
    with UploadLedger(tmp_path / "daily-notes.db").exclusive():
        assert command(answer="y") == 1
    assert not server.sessions
    assert "Another upload is running" in capsys.readouterr().err
    assert command(answer="y") == 0


# --- the daily job ---


@pytest.fixture
def job(server, ledger, tmp_path, monkeypatch):
    """Runs the job over January 1, 2, 3... with the given approvals, at 9:59 on January 1."""
    monkeypatch.setattr(publishing, "validate_video", lambda *_: report(True))
    monkeypatch.setattr(publishing, "_thumbnail", lambda *_: b"picture")
    monkeypatch.setattr(publishing.time, "sleep", lambda _: None)
    server.states = ["succeeded"]
    said = []

    def run(*approvals, now=BEFORE, without=(), connect=server.client):
        entries = [original(date=date(2027, 1, n), approval=a) for n, a in enumerate(approvals, 1)]
        planned = calendar(*entries)

        def plan(entry):
            video = tmp_path / f"{entry.date}.mp4"
            if entry.date.day not in without:
                video.write_bytes(FILE + str(entry.date).encode())
                record = made_from(entry)
                manifest_path(video).write_text(json.dumps(record), "utf-8")
            return make_plan(entry, planned, OPTIONS, None, video, now=now)

        return automatic.run(planned, ledger, plan, connect, said.append, now=now)

    run.said = said
    return run


YES, WAIT, NO = "approved", "pending", "rejected"


def test_the_job_schedules_approved_days_only(job, server):
    problems = job(YES, WAIT, NO, YES)
    times = [v["body"]["status"] for v in server.videos]
    assert [t["publishAt"][:10] for t in times] == ["2027-01-01", "2027-01-04"]
    assert all(t["privacyStatus"] == "private" for t in times)
    assert problems == [
        "2027-01-02: waits for your approval."
    ]  # a rejected day is meant to be empty


def test_the_job_never_publishes_late_or_twice(job, server):
    assert job(YES, YES, YES, YES, YES, now=AFTER) == []
    assert [v["body"]["status"]["publishAt"][8:10] for v in server.videos] == [
        "02",
        "03",
        "04",
        "05",
    ]
    assert job(YES, YES, YES, YES, YES, now=AFTER) == []
    assert len(server.videos) == len(server.thumbnails) == 4


def test_the_job_needs_no_sign_in_when_there_is_nothing_to_do(job):
    job(YES, YES, YES, YES)

    def expired():
        raise YouTubeError("Sign in again.")

    assert job(YES, YES, YES, YES, connect=expired) == []


def test_an_expired_sign_in_is_reported_while_days_wait(job, server):
    def expired():
        raise YouTubeError("Sign in again.")

    assert job(YES, YES, YES, YES, connect=expired)[0] == "Sign in again."
    assert not server.videos


def test_a_missing_video_does_not_hold_up_the_others(job, server):
    problems = job(YES, YES, YES, YES, without=(2,))
    assert len(server.videos) == 3
    assert "no finished video" in problems[0]


def test_the_daily_limit_is_no_problem_while_the_next_days_are_up(job, server):
    server.daily_limit = 5
    assert job(*[YES] * 8) == []
    server.daily_limit = 100
    assert job(*[YES] * 8) == []
    assert len(server.videos) == 8


def test_refused_thumbnails_are_mentioned_once_and_are_no_failure(job, server):
    server.thumbnails_allowed = False
    assert job(YES, YES, YES, YES) == []
    assert sum("Thumbnails" in line for line in job.said) == 1
    server.thumbnails_allowed = True
    job(YES, YES, YES, YES)
    assert len(server.thumbnails) == 4


def test_the_end_of_the_calendar_is_announced(job):
    assert job(YES, YES) == [
        "2027-01-03: the calendar has no entry.",
        "2027-01-04: the calendar has no entry.",
    ]


def test_approving_changes_nothing_else_in_the_file(tmp_path):
    old = load_calendar.__defaults__[0].read_text("utf-8")
    old = old.replace("    approval: approved\n", "")
    new = with_approval(
        with_approval(old, [date(2027, 1, 2)]), [date(2027, 1, 2), date(2027, 1, 31)]
    )
    added = [line for line in new.splitlines() if line == "    approval: approved"]
    assert len(added) == 2
    assert new.replace("    approval: approved\n", "") == old
    copy = tmp_path / "calendar.yaml"
    copy.write_text(new, "utf-8")
    approved = [e.date.day for e in load_calendar(copy).entries if e.approval == "approved"]
    assert approved == [2, 31]


# --- signing in ---


@pytest.fixture
def google(tmp_path):
    folder = tmp_path / "secrets"
    folder.mkdir()
    app = {"installed": {"client_id": "id", "client_secret": "hush"}}
    (folder / "youtube-client.json").write_text(json.dumps(app))
    forms = []

    def token(request):
        forms.append({k: v[0] for k, v in parse_qs(request.content.decode()).items()})
        return httpx.Response(
            200, json={"access_token": "a", "refresh_token": "r", "scope": " ".join(SCOPES)}
        )

    sign_in = GoogleSignIn(folder, client=httpx.Client(transport=httpx.MockTransport(token)))
    sign_in.forms = forms
    return sign_in


def browser(reply):
    """Visits the page Google would send the owner back to."""

    def show(link):
        query = {k: v[0] for k, v in parse_qs(urlsplit(link).query).items()}
        visits = reply(query["state"])

        def visit():
            for params in visits:
                httpx.get(query["redirect_uri"], params=params, trust_env=False)

        threading.Thread(target=visit, daemon=True).start()

    return show


def test_sign_in_is_saved_for_the_owner_only(google):
    forged = {"state": "forged", "code": "theirs"}
    google.sign_in(browser(lambda state: [{}, forged, {"state": state, "code": "mine"}]))
    assert google.forms[0]["code"] == "mine"
    assert len(google.forms[0]["code_verifier"]) >= 43
    assert stat.S_IMODE(google.token_file.stat().st_mode) == 0o600
    assert google.access_token() == "a"
    assert google.forms[1]["refresh_token"] == "r"


def test_refused_permission_saves_nothing(google):
    with pytest.raises(YouTubeError, match="access_denied"):
        google.sign_in(browser(lambda state: [{"state": state, "error": "access_denied"}]))
    assert not google.token_file.exists()


def test_publishing_before_signing_in_says_what_to_do(google, tmp_path):
    with pytest.raises(ConfigError, match="youtube login"):
        google.access_token()
    with pytest.raises(ConfigError, match="README"):
        GoogleSignIn(tmp_path / "elsewhere").access_token()
