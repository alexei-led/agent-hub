"""Images and voice notes of the user, in files that an agent can open by path."""

from __future__ import annotations

import os
import re
import secrets
import subprocess
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_hub import log
from agent_hub.store import HubError

MOST = 25 << 20  # bytes
DAYS = 90
IMAGES = {"png": "image/png", "jpg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"}
SOUNDS = {
    "m4a": "audio/mp4",
    "wav": "audio/wav",
    "mp3": "audio/mpeg",
    "caf": "audio/x-caf",
    "aiff": "audio/aiff",
}
NAME = re.compile(rf"[0-9a-f]{{32}}\.({'|'.join([*IMAGES, *SOUNDS])})")
HEIC = (b"heic", b"heix", b"hevc", b"mif1", b"msf1", b"avif", b"avis")
# The page would paste the clipboard itself, but agterm gives a page no pasted files.
CLIPBOARD = """
ObjC.import("AppKit");
function run([path]) {
  const board = $.NSPasteboard.generalPasteboard;
  let data = board.dataForType("public.png");
  if (data.isNil()) {
    const tiff = board.dataForType("public.tiff");
    if (tiff.isNil()) return "";
    data = $.NSBitmapImageRep.imageRepWithData(tiff).representationUsingTypeProperties(4, $());
  }
  return data.writeToFileAtomically(path, true) ? "saved" : "";
}
"""


def folder() -> Path:
    return log.home() / "files"


def ending(data: bytes) -> str:
    """The type from the content: a name from a phone or a page can be wrong."""
    if data.startswith(b"\x89PNG\r\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[:4] == b"RIFF":
        return {b"WEBP": "webp", b"WAVE": "wav"}.get(data[8:12], "")
    if data[4:8] == b"ftyp":
        return "heic" if data[8:12] in HEIC else "m4a"
    if data[:4] == b"FORM" and data[8:12] in (b"AIFF", b"AIFC"):
        return "aiff"
    if data[:6] == b"caff\x00\x01":
        return "caf"
    if (data[:3] == b"ID3" and data[3:4] in (b"\x02", b"\x03", b"\x04")) or (
        len(data) > 1 and data[0] == 0xFF and data[1] & 0xE6 == 0xE2
    ):
        return "mp3"
    return ""


def fresh(kind: str) -> Path:
    """The path of a new file. Old files go."""
    folder().mkdir(parents=True, exist_ok=True, mode=0o700)
    log.prune(folder(), DAYS)
    return folder() / f"{secrets.token_hex(16)}.{kind}"


def keep(data: bytes) -> str:
    """The name of the new file. Agents do not read the HEIC of an iPhone, so it becomes a JPEG."""
    kind = ending(data)
    if not kind:
        raise HubError("this is not an image or a sound that the hub knows")
    if len(data) > MOST:
        raise HubError(f"the file is larger than {MOST >> 20} MB")
    path = fresh(kind)
    log.append(path, "")  # with the rights for the user only
    path.write_bytes(data)
    if kind != "heic":
        return path.name
    new = path.with_suffix(".jpg")
    try:
        done = subprocess.run(
            ["sips", "-s", "format", "jpeg", str(path), "--out", str(new)],
            check=False,
            capture_output=True,
            timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise HubError("cannot read this HEIC image") from error
    finally:
        path.unlink()
    if done.returncode or not new.exists():
        raise HubError("cannot read this HEIC image")
    os.chmod(new, 0o600)
    return new.name


def paste() -> str:
    """The image in the clipboard of this Mac. It reads nothing else from there."""
    with TemporaryDirectory() as place:
        path = Path(place) / "clipboard.png"
        try:
            done = subprocess.run(
                ["osascript", "-l", "JavaScript", "-", str(path)],
                check=False,
                capture_output=True,
                input=CLIPBOARD,
                text=True,
                timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise HubError(f"cannot read the clipboard: {type(error).__name__}") from error
        if done.returncode or done.stdout.strip() != "saved":
            raise HubError("the clipboard of the Mac has no image")
        return keep(path.read_bytes())


def find(name: str) -> Path:
    path = folder() / name
    if not NAME.fullmatch(name) or not path.is_file():
        raise HubError("this file is gone: attach it again")
    return path


def sound(name: str) -> bool:
    return name.rpartition(".")[2] in SOUNDS


def drop(names: list[str]) -> None:
    for name in names:
        if NAME.fullmatch(name):
            (folder() / name).unlink(missing_ok=True)


def copies(names: list[str]) -> list[str]:
    """For a draft whose files a task has too: each of them can go without the other."""
    made = []
    for name in names:
        with suppress(HubError):  # the file is gone
            old = find(name)
            new = fresh(old.suffix.lstrip("."))
            try:
                log.append(new, "")  # with the rights for the user only
                new.write_bytes(old.read_bytes())
            except OSError as error:
                log.failed("server.error", error, call="copy")
                new = old  # one file for both is better than none
            made.append(new.name)
    return made


def told(names: list[str]) -> str:
    """What the agent reads about the files below the text of the user."""
    images = [f"- {find(name)}" for name in names if not sound(name)]
    parts = ["Images of the user. Open each one first:\n" + "\n".join(images)] if images else []
    if any(map(sound, names)):
        parts.append("Words from a voice note can be wrong, mostly names and terms: check what they mean.")
    return "\n\n".join(parts)
