"""Reads the words on a screenshot with Windows' own text reader. Nothing leaves this PC, so it needs no card.

Some pages and apps do not describe everything they show: on swiggy.com the ADD buttons, the sign-in panel and the address
search are missing from what Windows tells a screen reader. A model that cannot see pictures was blind there (20 Dec 2026: it
uploaded the picture, read the answer's 0-1000 positions as pixels, and clicked on empty page). Here the words come with
their exact places, so such a button is clicked by its number like any other.

Uses a single persistent PowerShell WinRT worker (loading Windows.Media.Ocr once and reading PNG files via
System.IO.File + AsRandomAccessStream instead of StorageFile) to cut repeated OCR calls from ~765 ms to ~23 ms."""
from __future__ import annotations

import atexit
import json
import os
import re
import subprocess
import tempfile
import threading
from pathlib import Path

TIMEOUT_S = 12
STARTUP_TIMEOUT_S = 15
MAX_LINES = 120

WORKER_SCRIPT = r"""
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=New-Object Text.UTF8Encoding $false
[Console]::InputEncoding=New-Object Text.UTF8Encoding $false
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.BitmapDecoder,Windows.Foundation,ContentType=WindowsRuntime]
$asTask=([System.WindowsRuntimeSystemExtensions].GetMethods()|Where-Object{$_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'})[0]
function Wait-Result($operation,$type){$task=$asTask.MakeGenericMethod($type).Invoke($null,@($operation));$task.Wait();$task.Result}
$reader=[Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
while($true){
  $imgPath=[Console]::In.ReadLine()
  if($null -eq $imgPath){break}
  $imgPath=$imgPath.Trim()
  if(-not $imgPath){continue}
  try{
    if($null -eq $reader){[Console]::Out.WriteLine('[]');[Console]::Out.Flush();continue}
    $fs=[System.IO.File]::OpenRead($imgPath)
    try{
      $ras=[System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($fs)
      try{
        $decoder=Wait-Result ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($ras)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap=Wait-Result ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        try{
          $found=Wait-Result ($reader.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
          $lines=@(foreach($line in $found.Lines){,@(foreach($word in $line.Words){$b=$word.BoundingRect;,@($word.Text,[int]$b.X,[int]$b.Y,[int]($b.X+$b.Width),[int]($b.Y+$b.Height))})})
          $json=ConvertTo-Json -Compress -Depth 5 -InputObject $lines
          if([string]::IsNullOrEmpty($json)){$json='[]'}
          [Console]::Out.WriteLine($json)
        }finally{
          $bitmap.Dispose()
        }
      }finally{
        $ras.Dispose()
      }
    }finally{
      $fs.Dispose()
    }
  }catch{
    [Console]::Out.WriteLine('[]')
  }
  [Console]::Out.Flush()
}
"""


class _OcrWorker:
    """Lazy, thread-safe, auto-restarting persistent WinRT OCR worker."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        atexit.register(self.close)

    def _spawn(self) -> subprocess.Popen[str]:
        shell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        return subprocess.Popen(
            [str(shell), "-NoProfile", "-NonInteractive", "-Command", WORKER_SCRIPT],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            bufsize=1,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    def _kill_locked(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def close(self) -> None:
        with self._lock:
            self._kill_locked()

    def recognize(self, img_path: str) -> list:
        with self._lock:
            started = False
            if self._proc is None or self._proc.poll() is not None:
                self._proc = self._spawn()
                started = True
            proc = self._proc
            assert proc.stdin is not None and proc.stdout is not None
            timeout = STARTUP_TIMEOUT_S if started else TIMEOUT_S
            try:
                proc.stdin.write(img_path + "\n")
                proc.stdin.flush()
            except OSError:
                self._kill_locked()
                return []

            result: list[str] = []

            def _reader() -> None:
                try:
                    result.append(proc.stdout.readline())
                except Exception:
                    result.append("")

            thread = threading.Thread(target=_reader, daemon=True)
            thread.start()
            thread.join(timeout)
            if thread.is_alive() or not result or not result[0]:
                self._kill_locked()
                return []
            try:
                data = json.loads(result[0])
                return data if isinstance(data, list) else []
            except ValueError:
                return []


_WORKER = _OcrWorker()


def close_worker() -> None:
    """Stop the persistent OCR worker cleanly (safe to call when idle or in tests)."""
    _WORKER.close()


def pieces(lines) -> list[dict]:
    """Words into runs of text. Windows joins words of one height right across the screen (a price on the left and ADD on the
    right), so a wide gap starts a new run."""
    out = []
    for words in lines if isinstance(lines, list) else []:
        run = None
        for word in words if isinstance(words, list) else []:
            if not isinstance(word, list) or len(word) != 5: continue
            text, x1, y1, x2, y2 = str(word[0]), *(int(n) for n in word[1:])
            if run and x1 - run["rect"][2] <= max(y2 - y1, run["rect"][3] - run["rect"][1]) * 1.3:
                run["text"] += " " + text
                r = run["rect"]; run["rect"] = [r[0], min(r[1], y1), max(r[2], x2), max(r[3], y2)]
            else:
                run = {"text": text, "rect": [x1, y1, x2, y2]}; out.append(run)
    return out


def read(picture: bytes) -> list[dict]:
    """[{text, rect}] in the picture's own pixels; [] when Windows cannot read it. Never raises: it only adds to a look."""
    if os.name != "nt" or not picture: return []
    path = None
    try:
        handle, path = tempfile.mkstemp(suffix=".png", prefix="smara-look-")
        with os.fdopen(handle, "wb") as stream: stream.write(picture)
        return pieces(_WORKER.recognize(str(Path(path).resolve())))
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        return []
    finally:
        if path:
            try: os.unlink(path)
            except OSError: pass


def _plain(text) -> str:
    return re.sub(r"[\W_]+", "", str(text or "").lower())


def differs(before: bytes | None, after: bytes | None, box=None) -> bool | None:
    """Whether two pictures of a window differ, in `box` or anywhere. None when that cannot be told (no picture, another size)."""
    if not before or not after: return None
    if before == after: return False
    try:
        import io
        from PIL import Image, ImageChops
        a, b = (Image.open(io.BytesIO(p)).convert("L") for p in (before, after))
        if a.size != b.size: return None
        if box:
            area = (max(box[0], 0), max(box[1], 0), min(box[2], a.width), min(box[3], a.height))
            if area[2] <= area[0] or area[3] <= area[1]: return None
            a, b = a.crop(area), b.crop(area)
        # A blinking caret or a smoothed edge is not a change: count the pixels that clearly moved.
        moved = sum(ImageChops.difference(a, b).histogram()[40:])
        return moved > max(20, a.width * a.height * (.04 if box else .0005))
    except (OSError, ValueError):
        return None


CONTAINERS = {"Document", "Pane", "Window", "Group", "Custom", "List", "Table", "Tree", "Tab", "DataGrid", "ToolBar", "MenuBar", "Image"}


def unseen(found: list[dict], elements: list[dict]) -> list[dict]:
    """The runs of text that no control in the list already tells about, in reading order. In a browser only the page counts (its own
    buttons and tabs are always listed), and nothing is read out of a password, code or card box."""
    page = next((e["rel"] for e in elements if e["type"] == "Document"), None)
    out = []
    for item in found:
        x1, y1, x2, y2 = item["rect"]; x, y = (x1 + x2) // 2, (y1 + y2) // 2
        words = _plain(item["text"])
        if len(words) < 2 and not words.isdigit(): continue
        if page and not (page[0] <= x <= page[2] and page[1] <= y <= page[3]): continue
        here = [e for e in elements if e["type"] not in CONTAINERS and e["rel"][0] - 4 <= x <= e["rel"][2] + 4 and e["rel"][1] - 4 <= y <= e["rel"][3] + 4]
        if any(e.get("sensitive") for e in here): continue
        known = [_plain(str(e.get("name") or "") + str(e.get("value") or "")) for e in here]
        if any(words in k or (len(k) > 2 and k in words) for k in known): continue
        out.append(item)
    out.sort(key=lambda i: (i["rect"][1] // 12, i["rect"][0]))
    return out[:MAX_LINES]
