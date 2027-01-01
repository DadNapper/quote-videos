"""Turns a generation from the ElevenLabs history into the default narrator.

The generation is the source of truth: values it did not record fall back to ElevenLabs' own
defaults, never to whatever narrator.yaml held before.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from ..config import Delivery, Narrator, describe_validation
from ..errors import ConfigError
from .elevenlabs import HistoryItem, supported_voice_settings

# ElevenLabs name -> name in narrator.yaml
_NAMES = {
    "stability": "stability",
    "similarity_boost": "similarity",
    "style": "style",
    "use_speaker_boost": "speaker_boost",
    "speed": "speed",
    "clone_strength": "clone_strength",
}


@dataclass(frozen=True)
class SettingChange:
    name: str
    before: Any
    after: Any
    note: str = ""


@dataclass(frozen=True)
class NarratorImport:
    item: HistoryItem
    narrator: Narrator
    # Recorded by ElevenLabs, but this app has no equivalent.
    unknown: dict[str, Any]

    def changes(self, current: Narrator) -> list[SettingChange]:
        """Every imported value beside the one in use now."""
        supported = supported_voice_settings(self.narrator.model)
        rows = [
            SettingChange("voice_id", current.voice_id, self.narrator.voice_id),
            SettingChange("model", current.model, self.narrator.model),
        ]
        for theirs, ours in _NAMES.items():
            after = getattr(self.narrator.delivery, ours)
            recorded = self.item.settings.get(theirs) is not None
            if theirs == "clone_strength" and not recorded:
                continue
            notes = []
            if not recorded:
                notes.append("not recorded; ElevenLabs default")
            if theirs not in supported:
                notes.append(f"not sent to {self.narrator.model}")
            rows.append(
                SettingChange(ours, getattr(current.delivery, ours), after, "; ".join(notes))
            )
        return rows


def is_importable(item: HistoryItem) -> bool:
    """Multi-speaker dialogue, for one, has no single voice to import."""
    return bool(item.voice_id and item.model and item.settings)


def import_narrator(item: HistoryItem, base: Narrator) -> NarratorImport:
    """base supplies what the history does not cover: seed, pauses, loudness, pronunciations."""
    if not is_importable(item):
        raise ConfigError(
            f"Generation {item.item_id} has no single voice, model and settings to import. "
            "Choose a single-voice Text to Speech generation."
        )
    recorded = {k: v for k, v in item.settings.items() if v is not None}
    values = {_NAMES[k]: v for k, v in recorded.items() if k in _NAMES}
    try:
        delivery = Delivery(**values, seed=base.delivery.seed)
    except ValidationError as error:
        raise ConfigError(describe_validation(f"Generation {item.item_id}", error)) from None
    narrator = base.model_copy(
        update={
            "provider": "elevenlabs",
            "voice_id": item.voice_id,
            "model": item.model,
            "delivery": delivery,
        }
    )
    return NarratorImport(item, narrator, {k: v for k, v in recorded.items() if k not in _NAMES})


def save_narrator(imported: NarratorImport, path: Path) -> None:
    """Change only the imported values in narrator.yaml; comments and the rest stay."""
    new, item = imported.narrator, imported.item
    name = " ".join(item.voice_name.split())
    origin = f"{name + ', ' if name else ''}imported {date.today()} from generation {item.item_id}"
    top = {"provider": new.provider, "voice_id": new.voice_id, "model": new.model}
    delivery = new.delivery.model_dump(exclude={"seed"}, exclude_none=True)
    text = path.read_text(encoding="utf-8")
    if new.delivery.clone_strength is None and re.search(r"^\s+clone_strength:", text, re.M):
        delivery["clone_strength"] = None
    updated = _edit_yaml(text, top, delivery, {"voice_id": origin})
    try:
        correct = Narrator.model_validate(yaml.safe_load(updated)) == new
    except (yaml.YAMLError, ValidationError):
        correct = False
    if not correct:
        values = "\n".join(f"  {k}: {json.dumps(v)}" for k, v in (top | delivery).items())
        raise ConfigError(
            f"{path.name} is laid out in a way that cannot be edited safely, so it was not "
            f"changed. Set these yourself:\n{values}"
        )
    _replace(path, updated)


def _edit_yaml(
    text: str, top: dict[str, Any], delivery: dict[str, Any], comments: dict[str, str]
) -> str:
    top, delivery = dict(top), dict(delivery)
    lines: list[str] = []
    section, insert_at, indent = "", None, "  "
    for line in text.splitlines():
        match = re.match(r"(\s*)(\w+):(.*)$", line)
        if match:
            space, key, rest = match.groups()
            if not space:
                section = key
            pending = top if not space else delivery if section == "delivery" else {}
            if key in pending:
                comment = re.search(r"\s+#.*$", rest)
                tail = f"  # {comments[key]}" if key in comments else comment[0] if comment else ""
                line = f"{space}{key}: {json.dumps(pending.pop(key), ensure_ascii=False)}{tail}"
            if section == "delivery":
                insert_at, indent = len(lines) + 1, space or indent
        lines.append(line)
    added = [f"{indent}{k}: {json.dumps(v)}" for k, v in delivery.items()]
    if insert_at is None:
        lines += ["delivery:", *added]
    else:
        lines[insert_at:insert_at] = added
    lines += [
        f"{k}: {json.dumps(v, ensure_ascii=False)}"
        + (f"  # {comments[k]}" if k in comments else "")
        for k, v in top.items()
    ]
    return "\n".join(lines) + "\n"


_ENV_VOICE = re.compile(r"^(?=[ \t]*(?:export[ \t]+)?ELEVENLABS_VOICE_ID[ \t]*=)", re.M | re.I)


def env_file_sets_voice(path: Path) -> bool:
    return path.is_file() and bool(_ENV_VOICE.search(path.read_text(encoding="utf-8")))


def disable_env_voice(path: Path) -> None:
    """Comment out ELEVENLABS_VOICE_ID in .env, leaving every other line as it is."""
    _replace(path, _ENV_VOICE.sub("# ", path.read_text(encoding="utf-8")))


def _replace(path: Path, text: str) -> None:
    path = path.resolve()
    fd, temporary = tempfile.mkstemp(dir=path.parent)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        out.write(text)
    shutil.copymode(path, temporary)
    os.replace(temporary, path)
