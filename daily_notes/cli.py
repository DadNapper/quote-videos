"""Command line: daily-notes <command>."""

from __future__ import annotations

import argparse
import html
import json
import logging
import sys
from pathlib import Path

from .config import Narrator, Settings, load_narrator, load_settings
from .content.message import normalize
from .errors import ConfigError, DailyNotesError
from .media import MediaTools
from .pipeline import manifest_path, render_short, render_still, validate_video
from .speech.service import SpeechService, make_provider
from .storage.usage import UsageLedger
from .templates import AnimationMode, Template, load_template, template_names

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
        sub.add_argument("--signature", help="channel signature written on the note")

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

    voices = commands.add_parser("voices", help="Find and compare narrators")
    voice_commands = voices.add_subparsers(required=True, metavar="command")
    command(voice_commands, "list", _voices, "List your account's voices with free samples")
    audition = command(voice_commands, "audition", _audition, "Read one message in several voices")
    provider_option(audition)
    audition.add_argument("voices", nargs="*", help="voice names or IDs")
    audition.add_argument("--text", help="what to read; defaults to config/narrator.yaml")
    audition.add_argument("--model", help="compare using another speech model")
    audition.add_argument("--yes", action="store_true", help="do not ask before spending credits")
    return parser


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
        branding = template.branding.model_copy(update={"text": args.signature[:40]})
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
    )
    print(f"{result.video}  ({result.duration:.1f}s, {result.billed_characters} paid characters)")
    return _print_report(result.report, verbose=args.verbose)


def _preview(args) -> None:
    image = render_still(_message(args), _template(args), show_safe_area=args.safe_area)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    image.save(args.output)
    print(args.output)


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
        raise ConfigError(
            "Name the voices to compare, e.g. `daily-notes voices audition Anna Ben`. "
            "`daily-notes voices list` shows them with free samples."
        )
    available = service.provider.voices()
    chosen = [_find_voice(name, available) for name in wanted or ["mock"]]
    text = normalize(args.text or narrator.audition.text)

    if service.provider.paid and not args.yes:
        print(
            f"This reads {len(text)} characters in {len(chosen)} voices: up to "
            f"{len(text) * len(chosen)} paid characters."
        )
        if input("Continue? [y/N] ").strip().lower() not in ("y", "yes"):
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
    page.write_text(
        "<!doctype html><meta charset=utf-8><title>Voice audition</title>"
        "<style>body{font:16px system-ui;max-width:42rem;margin:3rem auto;padding:0 1rem}"
        "audio{width:100%}</style><h1>Voice audition</h1>"
        f"<p>{html.escape(text)}</p><p>Model: {html.escape(narrator.model)}</p>" + "".join(rows),
        encoding="utf-8",
    )
    print(f"Compare them side by side: {page}")
    return 0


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
