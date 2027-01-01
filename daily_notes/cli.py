"""Command line: daily-notes <command>."""

from __future__ import annotations

import argparse
import html
import json
import logging
import mimetypes
import os
import re
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from . import config
from .config import Narrator, Settings, load_music_settings, load_narrator, load_settings
from .content.calendar import (
    CALENDAR,
    Calendar,
    Entry,
    find_problems,
    load_calendar,
    outputs,
    summary,
    with_approval,
    youtube_description,
    youtube_title,
)
from .content.message import parse_message
from .content.sources import SourceLibrary, check_sources
from .errors import ConfigError, DailyNotesError, SpeechError
from .media import SAMPLE_RATE, MediaTools
from .pipeline import manifest_path, narrate_message, render_short, render_stills, validate_video
from .speech.audio import audible_words, write_soundtrack
from .speech.elevenlabs import ElevenLabsProvider, HistoryItem
from .speech.importer import (
    NarratorImport,
    disable_env_voice,
    env_file_sets_voice,
    import_narrator,
    is_importable,
    save_narrator,
)
from .speech.service import SpeechService, make_provider, spoken_text
from .storage.uploads import UploadLedger
from .storage.usage import UsageLedger
from .templates import AnimationMode, Template, load_template, template_names
from .youtube import automatic
from .youtube.auth import GoogleSignIn
from .youtube.client import YouTube
from .youtube.publish import (
    add_thumbnail,
    as_planned,
    check_finished,
    due,
    load_youtube_options,
    make_plan,
    publish,
    right_channel,
)

DEFAULT_TEMPLATE = "sticky-note"


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    for noisy in ("PIL", "fontTools"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    try:
        return args.run(args) or 0
    except DailyNotesError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Cancelled.", file=sys.stderr)
        return 130


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="daily-notes", description=__doc__)
    parser.add_argument("-v", "--verbose", action="store_true")
    commands = parser.add_subparsers(required=True, metavar="command")

    def command(group, name: str, run, help_text: str):
        sub = group.add_parser(name, help=help_text, description=help_text)
        sub.set_defaults(run=run)
        return sub

    def message_options(sub):
        source = sub.add_mutually_exclusive_group(required=True)
        source.add_argument("--text", help="the message; use $'...\\n...' for line breaks")
        source.add_argument("--input", type=Path, help="plain-text file, or - for standard input")
        sub.add_argument("--template", default=DEFAULT_TEMPLATE, help="see `daily-notes templates`")
        sub.add_argument("--safe-area", action="store_true", help="draw the Shorts safe area")
        sub.add_argument("--signature", help="write this on the note instead of the logo")

    def provider_option(sub):
        sub.add_argument(
            "--provider",
            choices=["elevenlabs", "mock"],
            help="mock uses free placeholder tones instead of speech",
        )

    render = command(commands, "render", _render, "Turn a message into a finished Short")
    message_options(render)
    provider_option(render)
    render.add_argument("--voice", help="narrator voice ID")
    render.add_argument("--animation", choices=AnimationMode.__args__)
    render.add_argument("--output", type=Path, help="where to write the .mp4")

    preview = command(commands, "preview", _preview, "Save a still of the finished note (free)")
    message_options(preview)
    preview.add_argument("--output", type=Path, default=Path("output/preview.png"))

    validate = command(commands, "validate", _validate, "Check that a video is fit to publish")
    validate.add_argument("video", type=Path)

    command(commands, "templates", _templates, "List the visual templates")
    command(commands, "usage", _usage, "Show paid characters used this month")

    calendar = commands.add_parser("calendar", help="Check and build the content calendar")
    calendar_commands = calendar.add_subparsers(required=True, metavar="command")
    checker = command(calendar_commands, "check", _calendar_check, "Check the calendar's rules")
    checker.add_argument(
        "--sources", action="store_true", help="also compare every text with its published source"
    )
    builder = command(
        calendar_commands, "build", _calendar_build, "Write the review document and the JSON file"
    )
    renderer = command(
        calendar_commands, "render", _calendar_render, "Make the video for one day (not published)"
    )
    renderer.add_argument("date", type=date.fromisoformat, help="such as 2027-01-05")
    provider_option(renderer)
    reviewer = command(
        calendar_commands, "review", _calendar_review, "Make a page to watch the finished videos on"
    )
    approver = command(
        calendar_commands, "approve", _calendar_approve, "Allow days to be published by the timer"
    )
    approver.add_argument("dates", nargs="*", type=date.fromisoformat, help="such as 2027-01-05")
    approver.add_argument("--all", action="store_true", help="every day that has a finished video")
    approver.add_argument(
        "--except", dest="skip", nargs="+", type=date.fromisoformat, default=[], metavar="DATE"
    )
    for sub in (checker, builder, renderer, reviewer, approver):
        sub.add_argument("--calendar", type=Path, default=CALENDAR, help="the YAML file")

    youtube = commands.add_parser("youtube", help="Publish finished videos")
    youtube_commands = youtube.add_subparsers(required=True, metavar="command")
    command(youtube_commands, "login", _youtube_login, "Connect your YouTube channel")
    publisher = command(
        youtube_commands, "publish", _youtube_publish, "Upload one day's video; asks first"
    )
    publisher.add_argument(
        "date", nargs="?", type=date.fromisoformat, help="such as 2027-01-05; today if left out"
    )
    publisher.add_argument("--private", action="store_true", help="upload for your eyes only")
    publisher.add_argument(
        "--dry-run", action="store_true", help="show what would be published, then stop"
    )
    publisher.add_argument(
        "--again", action="store_true", help="upload a day that the records say is already up"
    )
    auto = command(
        youtube_commands, "auto", _youtube_auto, "Schedule approved videos; the timer runs this"
    )
    status = command(youtube_commands, "status", _youtube_status, "Show where each day stands")
    for sub in (publisher, auto, status):
        sub.add_argument("--calendar", type=Path, default=CALENDAR, help="the YAML file")

    voices = commands.add_parser("voices", help="Find and compare narrators")
    voice_commands = voices.add_subparsers(required=True, metavar="command")
    command(voice_commands, "list", _voices, "List your account's voices with free samples")
    audition = command(voice_commands, "audition", _audition, "Read one message in several voices")
    provider_option(audition)
    audition.add_argument(
        "voices", nargs="*", help="voice names or IDs; your configured narrator if none are given"
    )
    audition.add_argument("--text", help="what to read; defaults to config/narrator.yaml")
    audition.add_argument("--model", help="compare using another speech model")
    audition.add_argument("--yes", action="store_true", help="do not ask before spending credits")
    importer = command(
        voice_commands,
        "import",
        _import,
        "Make a generation from your ElevenLabs history the default narrator",
    )
    importer.add_argument("generation", nargs="?", help="history item ID, to skip the list")
    importer.add_argument("--search", help="only list generations matching this")
    importer.add_argument(
        "--limit", type=int, default=10, choices=range(1, 101), metavar="1-100", help="list length"
    )
    importer.add_argument("--text", help="what an audition reads; defaults to config/narrator.yaml")
    return parser


def _ask(question: str) -> str:
    try:
        return input(question).strip()
    except EOFError:
        print()
        return ""


def _message(args) -> str:
    if args.text is not None:
        return args.text
    try:
        return sys.stdin.read() if str(args.input) == "-" else args.input.read_text("utf-8")
    except OSError as error:
        raise ConfigError(f"Cannot read {args.input}: {error.strerror}") from None
    except UnicodeDecodeError:
        raise ConfigError(f"{args.input} is not a UTF-8 text file.") from None


def _template(args) -> Template:
    template = load_template(args.template)
    if args.signature is not None:
        if not template.branding:
            raise ConfigError(f"The '{template.name}' template has no place for a signature.")
        branding = template.branding.model_copy(update={"text": args.signature[:40], "logo": None})
        template = template.model_copy(update={"branding": branding})
    if animation := getattr(args, "animation", None):
        changed = template.animation.model_copy(update={"mode": animation})
        template = template.model_copy(update={"animation": changed})
    return template


def _ledger(settings: Settings) -> UsageLedger:
    return UsageLedger(
        settings.data_dir / "daily-notes.db", settings.elevenlabs_monthly_character_limit
    )


def _service(settings: Settings, provider: str) -> SpeechService:
    return SpeechService(
        make_provider(provider, settings), settings.data_dir / "cache" / "audio", _ledger(settings)
    )


def _render(args) -> int:
    settings = load_settings()
    narrator = load_narrator(settings)
    if args.voice:
        narrator = narrator.model_copy(update={"voice_id": args.voice})
    if args.output and args.output.suffix.lower() != ".mp4":
        raise ConfigError("--output must end in .mp4")
    result = render_short(
        _message(args),
        template=_template(args),
        narrator=narrator,
        speech=_service(settings, args.provider or narrator.provider),
        media=MediaTools.locate(settings),
        output_dir=settings.output_dir,
        output=args.output,
        show_safe_area=args.safe_area,
        music=load_music_settings(),
    )
    print(f"{result.video}  ({result.duration:.1f}s, {result.billed_characters} paid characters)")
    return _print_report(result.report, verbose=args.verbose)


def _preview(args) -> None:
    images = render_stills(_message(args), _template(args), show_safe_area=args.safe_area)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    for number, image in enumerate(images, 1):
        path = args.output if number == 1 else args.output.with_stem(f"{args.output.stem}-{number}")
        image.save(path)
        print(path)


def _validate(args) -> int:
    manifest = None
    record = manifest_path(args.video)
    if record.is_file():
        try:
            manifest = json.loads(record.read_text("utf-8"))
        except ValueError:
            raise ConfigError(f"{record} is damaged; render the video again.") from None
    else:
        print("No render manifest beside the video, so only technical checks are possible.")
    report = validate_video(MediaTools.locate(load_settings()), args.video, manifest)
    return _print_report(report, verbose=True)


def _print_report(report, *, verbose: bool) -> int:
    for name, ok, detail in report.checks:
        if verbose or not ok:
            print(f"  {'ok  ' if ok else 'FAIL'} {name}: {detail}")
    for warning in report.warnings:
        print(f"  note: {warning}")
    if report.passed:
        print("Validation passed.")
        return 0
    print("Validation FAILED. Do not publish this video.")
    return 1


def _templates(args) -> None:
    for name in template_names():
        print(f"{name:14} {load_template(name).description}")


def _print_problems(problems: list[str]) -> int:
    for problem in problems:
        print(f"  FAIL {problem}")
    return 1 if problems else 0


def _calendar_build(args) -> int:
    calendar, template = load_calendar(args.calendar), load_template(DEFAULT_TEMPLATE)
    if _print_problems(find_problems(calendar, template)):
        print("Nothing was written.")
        return 1
    for path, content in outputs(args.calendar, calendar, template).items():
        path.write_text(content, encoding="utf-8")
        print(path)
    return 0


def _calendar_check(args) -> int:
    calendar, template = load_calendar(args.calendar), load_template(DEFAULT_TEMPLATE)
    print("\n".join(summary(calendar, template)))
    failed = _print_problems(find_problems(calendar, template))
    if not failed:
        # Building needs valid entries, so this comparison waits until they are.
        for path, content in outputs(args.calendar, calendar, template).items():
            if not path.is_file() or path.read_text("utf-8") != content:
                failed |= _print_problems([f"{path.name} is out of date; run `calendar build`."])
    settings = load_settings()
    if load_narrator(settings).voice_id != calendar.pace.voice_id:
        print("  note: the narrator has changed since `pace` was measured; lengths may be wrong.")
    if args.sources:
        library = SourceLibrary(settings.data_dir / "cache" / "sources")
        failed |= _print_problems(check_sources(calendar, library))
    else:
        print("Sources were not compared; add --sources to do that.")
    print("Calendar check FAILED." if failed else "Calendar check passed.")
    return failed


def _entry(calendar: Calendar, day: date) -> Entry:
    entry = next((e for e in calendar.entries if e.date == day), None)
    if entry is None:
        raise ConfigError(f"The calendar has no entry for {day}.")
    return entry


def _calendar_video(settings: Settings, entry: Entry) -> Path:
    return settings.output_dir / "calendar" / f"{entry.date}-{entry.type}.mp4"


def _calendar_render(args) -> int:
    calendar, settings = load_calendar(args.calendar), load_settings()
    entry = _entry(calendar, args.date)
    template, narrator = load_template(DEFAULT_TEMPLATE), load_narrator(settings)
    if problems := find_problems(calendar, template):
        return _print_problems(problems)
    provider = args.provider or narrator.provider
    video = _calendar_video(settings, entry)
    if provider == "mock":
        video = video.with_stem(f"{video.stem}-placeholder-sound")
    result = render_short(
        entry.message,
        template=template,
        narrator=narrator,
        speech=_service(settings, provider),
        media=MediaTools.locate(settings),
        output_dir=settings.output_dir,
        output=video,
        music=load_music_settings(),
    )
    print(f"{result.video}  ({result.duration:.1f}s, {result.billed_characters} paid characters)")
    return _print_report(result.report, verbose=args.verbose)


def _calendar_review(args) -> None:
    calendar, settings = load_calendar(args.calendar), load_settings()
    cards = []
    for entry in calendar.entries:
        video = _calendar_video(settings, entry)
        try:
            check_finished(entry, video)
            player = f'<video controls preload=metadata width=270 src="{video.name}"></video>'
        except DailyNotesError as error:
            player = f"<p><b>{html.escape(str(error))}</b></p>"
        title = html.escape(youtube_title(entry, calendar))
        cards.append(
            f"<h2>{entry.date:%A, %B} {entry.date.day}: {title}</h2>"
            f"<p>{entry.date} &middot; {entry.approval}</p>{player}"
            f"<details><summary>YouTube description</summary><pre style='white-space:pre-wrap'>"
            f"{html.escape(youtube_description(entry, calendar))}</pre></details>"
        )
    page = settings.output_dir / "calendar" / "index.html"
    _write_page(page, "Review the videos", "".join(cards))
    print(page)


def _calendar_approve(args) -> int:
    calendar, settings = load_calendar(args.calendar), load_settings()
    if bool(args.dates) == args.all:
        raise ConfigError("Name the days to approve, or use --all.")
    chosen = [_entry(calendar, day) for day in args.dates] if args.all is False else []
    if args.all:
        chosen = [entry for entry in calendar.entries if entry.approval == "pending"]
    approved = []
    for entry in chosen:
        if entry.date in args.skip:
            continue
        try:
            check_finished(entry, _calendar_video(settings, entry))
            approved.append(entry.date)
        except DailyNotesError as error:
            print(f"  not approved: {error}")
    old = args.calendar.read_text("utf-8")
    args.calendar.write_text(with_approval(old, approved), encoding="utf-8")
    if _calendar_build(args):
        args.calendar.write_text(old, encoding="utf-8")
        return 1
    print(f"Approved {len(approved)}: {', '.join(map(str, approved)) or 'none'}")
    return 0


def _youtube_login(args) -> None:
    google = GoogleSignIn(config.ROOT / "secrets")
    google.sign_in(
        lambda link: print(
            f"Open this link, and choose the account or channel to publish to:\n\n{link}\n\n"
            "Waiting for you to finish in the browser..."
        )
    )
    channel = right_channel(YouTube(google.access_token()), load_youtube_options())
    print(f"Connected to the channel: {channel.title}")


def _connect() -> YouTube:
    youtube = YouTube(GoogleSignIn(config.ROOT / "secrets").access_token())
    right_channel(youtube, load_youtube_options())
    return youtube


def _youtube_auto(args) -> int:
    calendar, settings = load_calendar(args.calendar), load_settings()
    if problems := find_problems(calendar, load_template(DEFAULT_TEMPLATE)):
        return _print_problems(problems)
    ledger = UploadLedger(settings.data_dir / "daily-notes.db")
    options, media = load_youtube_options(), MediaTools.locate(settings)
    with ledger.exclusive():
        problems = automatic.run(
            calendar,
            ledger,
            lambda entry: make_plan(
                entry, calendar, options, media, _calendar_video(settings, entry)
            ),
            _connect,
            lambda line: print(line, flush=True),
        )
    if problems:
        print("Needs your attention:")
        return _print_problems(problems)
    print("All is well: the next days are on YouTube.")
    return 0


def _youtube_status(args) -> None:
    calendar, settings = load_calendar(args.calendar), load_settings()
    ledger = UploadLedger(settings.data_dir / "daily-notes.db")
    for entry in calendar.entries:
        at, known = due(entry, calendar), ledger.get(entry.date)
        if known and known.video_id:
            state = f"on YouTube  https://youtube.com/shorts/{known.video_id}"
        elif at <= datetime.now(at.tzinfo):
            state = "missed; the timer skips it"
        else:
            try:
                check_finished(entry, _calendar_video(settings, entry))
                state = f"{entry.approval}, video ready"
            except DailyNotesError:
                state = f"{entry.approval}, needs `calendar render {entry.date}`"
        print(f"{at:%a %Y-%m-%d %H:%M}  {state}")


def _youtube_publish(args) -> int:
    calendar, settings = load_calendar(args.calendar), load_settings()
    ledger = UploadLedger(settings.data_dir / "daily-notes.db")
    with ledger.exclusive():
        return _publish_day(args, calendar, settings, ledger)


def _publish_day(args, calendar: Calendar, settings: Settings, ledger: UploadLedger) -> int:
    entry = _entry(calendar, args.date or datetime.now(ZoneInfo(calendar.timezone)).date())
    if problems := find_problems(calendar, load_template(DEFAULT_TEMPLATE)):
        return _print_problems(problems)
    options, video = load_youtube_options(), _calendar_video(settings, entry)
    plan = make_plan(
        entry, calendar, options, MediaTools.locate(settings), video, private=args.private
    )
    done = None if args.again else ledger.get(entry.date)
    if done and done.video_id:
        print(f"{entry.date} is already on YouTube: https://youtube.com/shorts/{done.video_id}")
        if not done.thumbnail and not args.dry_run:
            _add_thumbnail(plan, done.video_id, _connect(), ledger)
        return 0

    snippet = plan.body["snippet"]
    print(f"Video:  {video}\nTitle:  {snippet['title']}\n")
    print("\n".join(f"  {line}".rstrip() for line in snippet["description"].splitlines()))
    print(f"\nTags:   {', '.join(snippet['tags'])}")
    print(f"Made for kids: {'yes' if options.made_for_kids else 'no'}")
    print(f"AI use declared: {'yes' if options.ai_disclosure else 'no'}")
    if args.dry_run:
        print(f"{plan.when}\n\nDry run: nothing was uploaded.")
        return 0
    youtube = YouTube(GoogleSignIn(config.ROOT / "secrets").access_token())
    channel = right_channel(youtube, options).title
    print(f"Channel: {channel}\n{plan.when}\n")
    if _ask(f"Upload it to the channel '{channel}'? [y/N] ").lower() not in ("y", "yes"):
        print("Nothing was uploaded.")
        return 0

    result = publish(plan, youtube, ledger, again=args.again)
    status = result.get("status", {})
    print(f"Uploaded: https://youtube.com/shorts/{result['id']}")
    if not as_planned(plan, result):
        print(
            f"  note: YouTube set it to '{status.get('privacyStatus')}', publishing at "
            f"{status.get('publishAt') or 'no set time'}. Check it in YouTube Studio."
        )
    _add_thumbnail(plan, result["id"], youtube, ledger)
    return 0


def _add_thumbnail(plan, video_id: str, youtube: YouTube, ledger: UploadLedger) -> None:
    """The video is already up, so a missing thumbnail is worth a note and not a failure."""
    print("Waiting for YouTube to process the video, then adding the thumbnail...")
    try:
        add_thumbnail(plan, video_id, youtube, ledger)
        print("Thumbnail added.")
    except DailyNotesError as error:
        print(
            f"  note: the video is up, but has no thumbnail yet. {error}\n"
            "  Custom thumbnails need a phone-verified channel: https://www.youtube.com/verify\n"
            f"  To retry: daily-notes youtube publish {plan.entry.date}"
        )


def _usage(args) -> None:
    ledger = _ledger(load_settings())
    limit = f" of {ledger.monthly_limit}" if ledger.monthly_limit else " (no limit set)"
    print(f"ElevenLabs characters this month: {ledger.used_this_month()}{limit}")


def _voices(args) -> None:
    provider = make_provider("elevenlabs", load_settings())
    for voice in provider.voices():
        labels = ", ".join(str(v) for v in voice.labels.values() if v)
        print(f"{voice.name}\n  id: {voice.voice_id}  ({voice.category})")
        if labels or voice.description:
            print(f"  {labels}{'. ' if labels else ''}{voice.description[:160]}")
        if voice.preview_url:
            print(f"  free sample: {voice.preview_url}")


def _audition(args) -> int:
    settings = load_settings()
    narrator: Narrator = load_narrator(settings)
    if args.model:
        narrator = narrator.model_copy(update={"model": args.model})
    service = _service(settings, args.provider or narrator.provider)
    wanted = args.voices or narrator.audition.voices
    if not wanted and service.provider.paid:
        if not narrator.voice_id:
            raise ConfigError(
                "Name the voices to compare, e.g. `daily-notes voices audition Anna Ben`. "
                "`daily-notes voices list` shows them with free samples."
            )
        text = args.text or narrator.audition.text
        _audition_narrator(settings, narrator, service, text, ask=not args.yes)
        return 0
    available = service.provider.voices()
    chosen = [_find_voice(name, available) for name in wanted or ["mock"]]
    text = spoken_text(parse_message(args.text or narrator.audition.text), {}).text

    if service.provider.paid and not args.yes:
        print(
            f"This reads {len(text)} characters in {len(chosen)} voices: up to "
            f"{len(text) * len(chosen)} paid characters."
        )
        if _ask("Continue? [y/N] ").lower() not in ("y", "yes"):
            print("Nothing was generated.")
            return 0

    folder = settings.output_dir / "auditions"
    folder.mkdir(parents=True, exist_ok=True)
    rows = []
    for voice in chosen:
        result = service.narrate(text, narrator, voice.voice_id)
        safe = "".join(c if c.isalnum() else "-" for c in voice.name).strip("-")[:40] or "voice"
        copy = folder / f"{safe}-{result.audio_path.stem[:8]}{result.audio_path.suffix}"
        copy.write_bytes(result.audio_path.read_bytes())
        rows.append(
            f"<h2>{html.escape(voice.name)}</h2><p>{html.escape(voice.description)}<br>"
            f"<code>ELEVENLABS_VOICE_ID={html.escape(voice.voice_id)}</code></p>"
            f'<audio controls src="{html.escape(copy.name)}"></audio>'
        )
        print(f"{voice.name}: {copy}")
    page = folder / "index.html"
    _write_page(
        page,
        "Voice audition",
        f"<p>{html.escape(text)}</p><p>Model: {html.escape(narrator.model)}</p>" + "".join(rows),
    )
    print(f"Compare them side by side: {page}")
    return 0


def _audition_narrator(
    settings: Settings, narrator: Narrator, service: SpeechService, text: str, *, ask: bool
) -> None:
    """One narrator, both as ElevenLabs delivers it and as it will sound in a video."""
    message, media = parse_message(text), MediaTools.locate(settings)
    if ask and service.provider.paid:
        count = len(spoken_text(message, narrator.pronunciations).text)
        print(f"This reads {count} characters with {narrator.model} (paid once).")
        if _ask("Continue? [y/N] ").lower() not in ("y", "yes"):
            print("Nothing was generated.")
            return
    narration, voice = narrate_message(message, narrator, service, media)
    folder = settings.output_dir / "auditions"
    folder.mkdir(parents=True, exist_ok=True)
    stem = f"narrator-{narration.audio_path.stem[:8]}"
    original = folder / f"{stem}-original{narration.audio_path.suffix}"
    original.write_bytes(narration.audio_path.read_bytes())
    finished = folder / f"{stem}-in-video.wav"
    write_soundtrack(media, voice.samples, finished, 0, len(voice.samples) / SAMPLE_RATE)
    print(f"  from ElevenLabs: {original}\n  in a video:      {finished}")
    print(
        f"  {narration.billed_characters} paid characters"
        f"{' (already generated)' if narration.cached else ''}, {voice.lufs:.1f} LUFS"
    )
    heard, total = audible_words(voice.samples, voice.words), len(voice.words)
    print(f"  word sync: {heard} of {total} words are timed over audible speech")
    if heard < total:
        print(
            "  The timings do not fully fit the audio. Check a short render before relying on it."
        )


def _import(args) -> int:
    settings = load_settings()
    provider = make_provider("elevenlabs", settings)
    if args.generation:
        item = provider.history_item(args.generation)
        print(f"Listen (free): {_history_audio(provider, item, settings) or 'audio unavailable'}")
    else:
        item = _choose_generation(provider, settings, args)
    if item is None:
        print("Nothing was changed.")
        return 0

    path = config.narrator_path()
    base = load_narrator(settings.model_copy(update={"elevenlabs_voice_id": ""}), path)
    imported = import_narrator(item, base)
    _print_import(imported, load_narrator(settings, path))
    service = SpeechService(provider, settings.data_dir / "cache" / "audio", _ledger(settings))
    while True:
        answer = _ask(
            "\n[a] audition these settings (paid)  [y] make default  [n] cancel: "
        ).lower()
        if answer in ("a", "audition"):
            text = args.text or imported.narrator.audition.text
            try:
                _audition_narrator(settings, imported.narrator, service, text, ask=True)
            except DailyNotesError as error:
                print(f"The audition failed: {error}")
        elif answer in ("y", "yes"):
            break
        elif answer in ("", "n", "no", "q"):
            print("Nothing was changed.")
            return 0
    save_narrator(imported, path)
    print(f"Saved to {path}.")
    _resolve_env_voice(settings, imported.narrator.voice_id)
    return 0


def _choose_generation(
    provider: ElevenLabsProvider, settings: Settings, args
) -> HistoryItem | None:
    items: list[HistoryItem] = []
    rows: list[str] = []
    cursor = None
    page = settings.output_dir / "auditions" / "history.html"
    while True:
        found = provider.history(limit=args.limit, search=args.search, after=cursor)
        cursor = found.next_cursor
        print("Fetching the existing audio (free)...")
        for item in filter(is_importable, found.items):
            items.append(item)
            audio = _history_audio(provider, item, settings)
            number, text = len(items), " ".join(item.text.split())
            title = f"{number}. {item.voice_name or item.voice_id}"
            about = f"{datetime.fromtimestamp(item.created):%Y-%m-%d %H:%M}  {item.model}"
            values = ", ".join(f"{k} {v}" for k, v in item.settings.items())
            print(f"{title}  {about}\n   {text[:90]}{'...' if len(text) > 90 else ''}")
            player = (
                f'<audio controls preload=none src="history/{html.escape(audio.name)}"></audio>'
                if audio
                else "<p>Audio unavailable.</p>"
            )
            rows.append(
                f"<h2>{html.escape(title)}</h2><p>{html.escape(about)}<br>{html.escape(values)}"
                f"</p><blockquote>{html.escape(text)}</blockquote>{player}"
            )
        if items:
            _write_page(page, "ElevenLabs history", "".join(rows))
            print(f"\nListen to them by number: {page}")
        elif not cursor:
            print("No importable Text to Speech generations were found.")
            return None
        while True:
            more = ", m for more" if cursor else ""
            answer = _ask(f"Number to import{more}, q to quit: ").lower()
            if answer == "m" and cursor:
                break
            if answer in ("", "q"):
                return None
            if answer.isdecimal() and 1 <= int(answer) <= len(items):
                return items[int(answer) - 1]
            print("That is not one of the choices.")


def _history_audio(
    provider: ElevenLabsProvider, item: HistoryItem, settings: Settings
) -> Path | None:
    suffix = mimetypes.guess_extension(item.content_type.split(";")[0].strip()) or ".mp3"
    safe = re.sub(r"[^A-Za-z0-9_-]", "-", item.item_id)
    path = settings.output_dir / "auditions" / "history" / (safe + suffix)
    if not path.exists():
        try:
            audio = provider.history_audio(item.item_id)
        except SpeechError as error:
            logging.getLogger(__name__).warning("No audio for %s: %s", item.item_id, error)
            return None
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(audio)
    return path


def _print_import(imported: NarratorImport, current: Narrator) -> None:
    item = imported.item
    print(f"\nVoice: {item.voice_name or '(unnamed)'}\n{'':15}{'now':24}imported")
    for row in imported.changes(current):
        mark = "*" if row.before != row.after else " "
        note = f"  ({row.note})" if row.note else ""
        print(f"{mark} {row.name:13}{_show(row.before):24}{_show(row.after)}{note}")
    for name, value in imported.unknown.items():
        print(f"  {name}: {_show(value)} was recorded, but this app cannot send it")
    print(f"  seed stays {_show(current.delivery.seed)}; the history does not record one")
    pauses = current.pauses
    if max(pauses.sentence, pauses.line_break, pauses.paragraph) > 0:
        print("  `pauses` in narrator.yaml will lengthen this voice's own pauses; 0 keeps them")


def _show(value) -> str:
    return "-" if value is None or value == "" else str(value)


def _resolve_env_voice(settings: Settings, voice_id: str) -> None:
    """ELEVENLABS_VOICE_ID outranks narrator.yaml, so it can silently undo an import."""
    override = settings.elevenlabs_voice_id
    if not override or override == voice_id:
        print("Every video now uses this narrator.")
        return
    print(f"\nELEVENLABS_VOICE_ID is set to another voice ({override}) and outranks narrator.yaml.")
    env = config.ROOT / ".env"
    if env_file_sets_voice(env):
        if _ask(f"Comment it out in {env}? [y/N] ").lower() not in ("y", "yes"):
            print("Left as it is: videos use that voice with the imported delivery settings.")
            return
        disable_env_voice(env)
        print("Commented out.")
    if os.environ.get("ELEVENLABS_VOICE_ID"):
        print(
            "This terminal also has it set. Run `unset ELEVENLABS_VOICE_ID` or open a new "
            "terminal; until then videos use the other voice."
        )
    else:
        print("Every video now uses this narrator.")


def _write_page(path: Path, title: str, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"<!doctype html><meta charset=utf-8><title>{title}</title>"
        "<style>body{font:16px system-ui;max-width:42rem;margin:3rem auto;padding:0 1rem}"
        f"audio{{width:100%}}</style><h1>{title}</h1>{body}",
        encoding="utf-8",
    )


def _find_voice(wanted: str, available):
    exact = [v for v in available if v.voice_id == wanted or v.name.casefold() == wanted.casefold()]
    close = exact or [v for v in available if v.name.casefold().startswith(wanted.casefold())]
    if len(close) == 1:
        return close[0]
    if close:
        raise ConfigError(f"'{wanted}' matches several voices: " + ", ".join(v.name for v in close))
    raise ConfigError(f"No voice called '{wanted}' in your account. See `daily-notes voices list`.")


if __name__ == "__main__":
    sys.exit(main())
