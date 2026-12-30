"""The microphone of this Mac. agterm gives none to its pages, but to the programs that run in it, as the hub does."""

from __future__ import annotations

import os
import secrets
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

from agent_hub import files, log
from agent_hub.store import HubError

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
    """One recording at a time."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.process: subprocess.Popen[str] | None = None
        self.path = Path()
        self.level, self.asked = -60, 0.0

    @property
    def on(self) -> bool:
        return self.process is not None

    def start(self, left: Callable[[str], None]) -> None:
        """left gets the name of a recording whose page is gone."""
        with self.lock:
            if self.process:
                raise HubError("the microphone records already")
            files.folder().mkdir(parents=True, exist_ok=True, mode=0o700)
            self.path = files.folder() / f"{secrets.token_hex(16)}.m4a"
            try:
                process = subprocess.Popen(
                    ["osascript", "-l", "JavaScript", "-e", RECORDER, str(self.path), str(MOST)],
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
                self.path.unlink(missing_ok=True)
                log.write("microphone.refused", first or "ended")
                raise HubError(REFUSED if first == "refused" else "the microphone does not work")
            self.process, self.level, self.asked = process, int(first), time.time()
        threading.Thread(target=self._follow, args=(process,), daemon=True).start()
        threading.Thread(target=self._watch, args=(process, left), daemon=True).start()

    def _follow(self, process: subprocess.Popen[str]) -> None:
        for line in process.stdout or ():
            if line.strip().lstrip("-").isdigit():
                self.level = int(line)

    def _watch(self, process: subprocess.Popen[str], left: Callable[[str], None]) -> None:
        while self.process is process:
            time.sleep(1)
            if self.process is process and time.time() - self.asked > ALONE:
                try:
                    left(self.stop())
                except HubError as error:
                    log.failed("microphone.error", error)
                return

    def listen(self) -> dict[str, int | bool]:
        """For the page. on is false when the longest time is over: then the page asks for the text."""
        self.asked = time.time()
        return {"on": bool(self.process and self.process.poll() is None), "level": self.level}

    def stop(self) -> str:
        """The name of the recording."""
        with self.lock:
            process, self.process = self.process, None
            if not process:
                raise HubError("the microphone does not record")
            stop = Path(f"{self.path}.stop")
            log.append(stop, "")
            try:
                process.wait(5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            finally:
                stop.unlink(missing_ok=True)
            if not self.path.exists():
                raise HubError("the microphone made no recording")
            os.chmod(self.path, 0o600)
            return self.path.name


microphone = Microphone()
