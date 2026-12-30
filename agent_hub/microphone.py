"""The microphone of this Mac. agterm gives none to its pages, but to the programs that run in it, as the hub does."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

from agent_hub import files, log
from agent_hub.store import HubError

Left = Callable[[str, tuple[str, str]], None]
MOST = 300  # seconds
ALONE = 60  # seconds without a page that asks. A hidden page asks rarely.
# It prints the level in dB ten times each second, and ends when the stop file is there or the hub is gone.
RECORDER = """
ObjC.import("AVFAudio");
ObjC.import("AVFoundation");
ObjC.bindFunction("getppid", ["int", []]);
function run([path, most]) {
  // 1 and 2: the user or the settings of the Mac refuse. 0: macOS asks the user now.
  const right = Number($.NSClassFromString("AVCaptureDevice").authorizationStatusForMediaType($("soun")));
  if (right === 1 || right === 2) return "refused";
  const format = { AVFormatIDKey: 1633772320, AVSampleRateKey: 16000, AVNumberOfChannelsKey: 1 };
  const recorder = $.AVAudioRecorder.alloc.initWithURLSettingsError($.NSURL.fileURLWithPath(path), $(format), null);
  if (recorder.isNil()) return "broken";
  recorder.meteringEnabled = true;
  if (!recorder.record) return "broken";
  const hub = $.getppid(), stop = $(path + ".stop"), end = Date.now() + most * 1000;
  while (Date.now() < end && $.getppid() === hub && !$.NSFileManager.defaultManager.fileExistsAtPath(stop)) {
    $.NSRunLoop.currentRunLoop.runUntilDate($.NSDate.dateWithTimeIntervalSinceNow(0.1));
    recorder.updateMeters;
    const level = Math.round(recorder.averagePowerForChannel(0));
    $.NSFileHandle.fileHandleWithStandardOutput.writeData($(`${level}\\n`).dataUsingEncoding(4));
  }
  recorder.stop;
}
"""
REFUSED = "macOS does not let agterm use the microphone: System Settings, Privacy & Security, Microphone"


class Microphone:
    """One recording at a time. Its name says to which page it belongs."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.process: subprocess.Popen[str] | None = None
        self.path = Path()
        self.place = ("", "")
        self.level, self.asked = -60, 0.0
        self.unsaved: set[str] = set()  # not yet a draft with its text: an update of the hub waits

    def start(self, place: tuple[str, str], left: Left) -> str:
        """The name of the recording. place is for its draft. left makes the draft if the page is gone."""
        with self.lock:
            if self.process:
                raise HubError("the microphone records already")
            path = files.fresh("m4a")
            try:
                process = subprocess.Popen(
                    ["osascript", "-l", "JavaScript", "-e", RECORDER, str(path), str(MOST)],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                )
            except OSError as error:
                raise HubError(f"cannot use the microphone: {error}") from error
            assert process.stdout
            first = process.stdout.readline().strip()
            if not first.lstrip("-").isdigit():
                process.wait()
                path.unlink(missing_ok=True)
                log.write("microphone.refused", first or "ended")
                raise HubError(REFUSED if first == "refused" else "the microphone does not work")
            self.process, self.path, self.place = process, path, place
            self.level, self.asked = int(first), time.time()
            self.unsaved.add(path.name)
        threading.Thread(target=self._follow, args=(process,), daemon=True).start()
        threading.Thread(target=self._watch, args=(process, path.name, left), daemon=True).start()
        return path.name

    def _follow(self, process: subprocess.Popen[str]) -> None:
        for line in process.stdout or ():
            if self.process is process and line.strip().lstrip("-").isdigit():
                self.level = int(line)

    def _watch(self, process: subprocess.Popen[str], name: str, left: Left) -> None:
        while self.process is process:
            time.sleep(1)
            if self.process is process and time.time() - self.asked > ALONE:
                try:
                    place = self.stop(name)  # before all that can fail
                except HubError:
                    return  # a page took it at this moment, or there is no recording
                try:
                    left(name, place)
                except (HubError, OSError, sqlite3.Error) as error:
                    log.failed("microphone.error", error)
                finally:
                    self.unsaved.discard(name)

    def listen(self, name: str) -> dict[str, int | bool]:
        """For the page. on is false when the longest time is over: then the page asks for the text."""
        with self.lock:
            if not self.process or self.path.name != name:
                return {"on": False, "level": -60}
            self.asked = time.time()
            return {"on": self.process.poll() is None, "level": self.level}

    def stop(self, name: str) -> tuple[str, str]:
        """The place for the draft."""
        with self.lock:
            process, path = self.process, self.path
            if not process or path.name != name:
                raise HubError("this recording is over. If it is not in Drafts, speak again")
            stop = Path(f"{path}.stop")
            try:
                log.append(stop, "")
                process.wait(5)
            except (OSError, subprocess.TimeoutExpired) as error:
                log.failed("microphone.error", error)
                process.kill()
                process.wait()
            finally:
                self.process = None
                stop.unlink(missing_ok=True)
            if not path.exists():
                self.unsaved.discard(name)
                log.write("microphone.error", "no recording")
                raise HubError("the microphone made no recording")
            os.chmod(path, 0o600)
            return self.place


microphone = Microphone()
