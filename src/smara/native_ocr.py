"""Reads the words on a screenshot with Windows' own text reader. Nothing leaves this PC, so it needs no card.

Some pages and apps do not describe everything they show: on swiggy.com the ADD buttons, the sign-in panel and the address
search are missing from what Windows tells a screen reader. A model that cannot see pictures was blind there (20 Dec 2026: it
uploaded the picture, read the answer's 0-1000 positions as pixels, and clicked on empty page). Here the words come with
their exact places, so such a button is clicked by its number like any other."""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

TIMEOUT_S = 12
MAX_LINES = 120
# Windows PowerShell 5.1 can call Windows' reader directly; the picture's path comes in by the environment, never in the script.
SCRIPT = r"""
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=New-Object Text.UTF8Encoding $false
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.BitmapDecoder,Windows.Foundation,ContentType=WindowsRuntime]
$null=[Windows.Storage.StorageFile,Windows.Foundation,ContentType=WindowsRuntime]
$asTask=([System.WindowsRuntimeSystemExtensions].GetMethods()|Where-Object{$_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'})[0]
function Wait-Result($operation,$type){$task=$asTask.MakeGenericMethod($type).Invoke($null,@($operation));$task.Wait();$task.Result}
$file=Wait-Result ([Windows.Storage.StorageFile]::GetFileFromPathAsync($env:SMARA_OCR_PICTURE)) ([Windows.Storage.StorageFile])
$stream=Wait-Result ($file.OpenAsync(0)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder=Wait-Result ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap=Wait-Result ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$reader=[Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if($null -eq $reader){'[]';exit}
$found=Wait-Result ($reader.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
$lines=@(foreach($line in $found.Lines){,@(foreach($word in $line.Words){$b=$word.BoundingRect;,@($word.Text,[int]$b.X,[int]$b.Y,[int]($b.X+$b.Width),[int]($b.Y+$b.Height))})})
$stream.Dispose()
ConvertTo-Json -Compress -Depth 5 -InputObject $lines
"""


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
        shell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        done = subprocess.run([str(shell), "-NoProfile", "-NonInteractive", "-Command", SCRIPT], capture_output=True, timeout=TIMEOUT_S,
                              env={**os.environ, "SMARA_OCR_PICTURE": str(Path(path).resolve())}, stdin=subprocess.DEVNULL,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return pieces(json.loads(done.stdout.decode("utf-8", "replace") or "[]"))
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
