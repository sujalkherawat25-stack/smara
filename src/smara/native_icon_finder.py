"""EXPERIMENT, off unless SMARA_ICON_FINDER=1: finds a button that has no words (a bin, a printer) on the picture of a window.

Windows describes most controls, and native_ocr reads the words of the rest. A drawn icon with neither is invisible to a model that
cannot see pictures. A small model that the owner starts on this PC (UI-Venus-1.5-2B, Apache-2.0, on llama.cpp, MIT) is asked where it is.
Nothing leaves this PC: the address is fixed to 127.0.0.1, with no proxy and no redirect.

It guesses, and in tests it pointed at a wrong icon when the asked one was not there. So: a second look at the cut-out must agree, its own
words for the cut-out go on the owner's card, and native_computer.critical_reason makes every such click ask the owner."""
from __future__ import annotations

import base64
import http.client
import io
import json
import os
import re

HOST, PORT = "127.0.0.1", 18766
TIMEOUT_S = 12
CUT = 28                    # half the side of the cut-out that is looked at again
ASK = "Outline the position corresponding to the instruction: {what}. The output should be only [x,y]. If the element is not in the picture, output [-1,-1]."


class Unavailable(ValueError):
    """The finder is off or not answering: carry on the usual way."""


def enabled() -> bool:
    return os.environ.get("SMARA_ICON_FINDER", "") == "1"


def _ask(picture: bytes, text: str, tokens: int) -> str:
    body = {"messages": [{"role": "user", "content": [
        {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(picture).decode()}},
        {"type": "text", "text": text}]}], "max_tokens": tokens, "temperature": 0}
    link = http.client.HTTPConnection(HOST, PORT, timeout=TIMEOUT_S)
    try:
        link.request("POST", "/v1/chat/completions", json.dumps(body), {"Content-Type": "application/json"})
        answer = link.getresponse()
        if answer.status != 200: raise Unavailable("The icon finder did not answer")
        return str(json.loads(answer.read(200_000))["choices"][0]["message"]["content"] or "")
    except (OSError, http.client.HTTPException, ValueError, KeyError, IndexError, TypeError):
        raise Unavailable("The icon finder is not running or did not answer in time. Go on without it.") from None
    finally:
        link.close()


def find(picture: bytes, what: str) -> dict | None:
    """{x, y, looks_like} in the picture's own pixels, or None when it is not there or the second look disagrees."""
    from PIL import Image
    try: image = Image.open(io.BytesIO(picture)).convert("RGB")
    except (OSError, ValueError): raise Unavailable("There is no picture of this window to search") from None
    numbers = re.fullmatch(r"\s*\[?\(?\s*(-?\d{1,4})\s*,\s*(-?\d{1,4})\s*\)?\]?\s*", _ask(picture, ASK.format(what=what), 32))
    if not numbers: return None
    x, y = (int(n) for n in numbers.groups())
    if not (0 <= x <= 1000 and 0 <= y <= 1000): return None
    x, y = min(x * image.width // 1000, image.width - 1), min(y * image.height // 1000, image.height - 1)      # it answers on a 0-1000 grid
    stream = io.BytesIO()
    image.crop((x - CUT, y - CUT, x + CUT, y + CUT)).resize((224, 224), Image.LANCZOS).save(stream, "PNG")
    if not _ask(stream.getvalue(), f"Is the thing in the middle of this picture {what}? Answer yes or no.", 4).strip().lower().startswith("yes"): return None
    looks = re.sub(r"[^\w \-]", " ", _ask(stream.getvalue(), "Name the icon or button in the middle of this picture in one to three words.", 12))
    return {"x": x, "y": y, "looks_like": " ".join(looks.split())[:30] or "a picture"}
