"""Windows desktop backend: window listing, activation, UIA tree, SendInput.

Not an OS sandbox. Policy (grants, expiry, critical-action approval, secret-field
refusal) lives in native_computer.py; this module only provides mechanisms plus
a deny list of apps that are never automated (terminals, password managers,
security/auth UI, the Run dialog, other agent hosts).
"""
import ctypes
from ctypes import wintypes
import hashlib
import io
import os
from pathlib import Path
import re
import time

# Apps Smara must never drive, even with a desktop grant (mirrors Codex's
# non-negotiable list): terminals, Run, auth/security UI, password managers,
# agent hosts.
DENIED_EXES = {
    "cmd.exe", "powershell.exe", "pwsh.exe", "windowsterminal.exe", "wt.exe", "conhost.exe", "openconsole.exe",
    "bash.exe", "wsl.exe", "mintty.exe", "powershell_ise.exe", "alacritty.exe", "wezterm.exe", "wezterm-gui.exe", "hyper.exe",
    "tabby.exe", "conemu.exe", "conemu64.exe", "cmder.exe", "warp.exe", "ghostty.exe", "kitty.exe", "putty.exe",
    "consent.exe", "credentialuibroker.exe", "logonui.exe", "lockapp.exe", "winlogon.exe", "securityhealthsystray.exe",
    "windowsdefender.exe", "msmpeng.exe", "msascui.exe", "mmc.exe", "regedit.exe", "secpol.msc", "taskmgr.exe",
    "1password.exe", "bitwarden.exe", "keepass.exe", "keepassxc.exe", "lastpass.exe", "dashlane.exe", "nordpass.exe", "enpass.exe",
    "chatgpt.exe", "codex.exe", "claude.exe", "claude-code.exe", "claude-desktop.exe", "smara.exe", "smara-desktop.exe",
}
DENIED_TITLES = re.compile(r"^(run|windows security|user account control|windows defender|credential|sign in to your account)\b", re.I)
SENSITIVE_FIELD = re.compile(r"pass(word|code|phrase)|\botp\b|one[- ]?time|verification code|\bcvv\b|\bcvc\b|security code|card number|credit card|debit card|\bpin\b|\bssn\b|secret|api[ _-]?key|token", re.I)

VK = {"return": 0x0D, "enter": 0x0D, "tab": 0x09, "escape": 0x1B, "esc": 0x1B, "space": 0x20, "backspace": 0x08, "delete": 0x2E,
      "del": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23, "page_up": 0x21, "pageup": 0x21, "prior": 0x21, "page_down": 0x22,
      "pagedown": 0x22, "next": 0x22, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
      "period": 0xBE, "comma": 0xBC, "minus": 0xBD, "equal": 0xBB, "plus": 0xBB, "slash": 0xBF, "backslash": 0xDC,
      "semicolon": 0xBA, "apostrophe": 0xDE, "grave": 0xC0, "bracketleft": 0xDB, "bracketright": 0xDD,
      "kp_add": 0x6B, "numpad_add": 0x6B, "kp_subtract": 0x6D, "numpad_subtract": 0x6D, "kp_multiply": 0x6A, "numpad_multiply": 0x6A,
      "kp_divide": 0x6F, "numpad_divide": 0x6F, "kp_decimal": 0x6E, "numpad_decimal": 0x6E, "kp_enter": 0x0D, "numpad_enter": 0x0D}
MODIFIERS = {"control": 0x11, "ctrl": 0x11, "control_l": 0x11, "control_r": 0x11, "shift": 0x10, "shift_l": 0x10, "shift_r": 0x10,
             "alt": 0x12, "alt_l": 0x12, "alt_r": 0x12, "menu": 0x12}
FORBIDDEN_KEYS = {"meta", "windows", "win", "super", "cmd", "command", "os", "meta_l", "meta_r", "super_l", "super_r", "win_l", "win_r"}
EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E}


def parse_chord(chord):
    """'Control_L+Shift+a' -> ([modifier vks], key vk). Rejects the Windows key."""
    if not isinstance(chord, str) or not chord.strip() or len(chord) > 80: raise ValueError("Invalid key chord")
    parts = [p.strip() for p in chord.split("+") if p.strip()] if chord.strip() != "+" else ["plus"]
    if chord.strip().endswith("++"): parts = [p.strip() for p in chord.strip()[:-2].split("+") if p.strip()] + ["plus"]
    mods, key = [], None
    for part in parts:
        low = part.lower()
        if low in FORBIDDEN_KEYS or low.startswith(("win+", "windows+", "meta+")): raise ValueError("The Windows key is never allowed")
        if low in MODIFIERS: mods.append(MODIFIERS[low]); continue
        if key is not None: raise ValueError("Only one non-modifier key per chord")
        if low in VK: key = VK[low]
        elif re.fullmatch(r"f([1-9]|1[0-9]|2[0-4])", low): key = 0x70 + int(low[1:]) - 1
        elif re.fullmatch(r"(kp|numpad)_[0-9]", low): key = 0x60 + int(low[-1])
        elif len(part) == 1 and part.isalnum() and part.isascii(): key = ord(part.upper())
        else: raise ValueError("Unknown key: " + part[:20])
    if key is None: raise ValueError("Chord has no key")
    # These do what the Windows key does: open the Start menu or Task Manager, or jump to another window. The app being worked
    # in loses the keyboard, and Windows then refuses to bring it back (19 Dec 2026: Control+Escape ended a task that way).
    if key == VK["escape"] and (0x11 in mods or 0x12 in mods) or key == VK["tab"] and 0x12 in mods:
        raise ValueError("That key leaves the app for Windows itself and is never allowed; to open an app use computer_launch")
    return mods, key


LAUNCH = {"notepad": ["notepad.exe"], "calc": ["calc.exe"], "paint": ["mspaint.exe"],
          "excel": ["C:/Program Files/Microsoft Office/root/Office16/EXCEL.EXE", "C:/Program Files (x86)/Microsoft Office/root/Office16/EXCEL.EXE"],
          "tally": ["C:/Program Files/TallyPrime/tally.exe", "C:/Program Files (x86)/TallyPrime/tally.exe", "C:/Program Files/Tally.ERP9/tally.exe", "C:/Program Files (x86)/Tally.ERP9/tally.exe"]}
# Apps found by their own entry in the Start menu, wherever they came from (Microsoft Store or an installer).
START_MENU = {"telegram": ("Telegram Desktop", "Telegram"), "whatsapp": ("WhatsApp",), "word": ("Word",), "powerpoint": ("PowerPoint",),
              "teams": ("Microsoft Teams",), "spotify": ("Spotify",), "vlc": ("VLC media player",)}


def start_menu_entry(names):
    """What opens the installed app with one of these exact names, or None."""
    import pythoncom
    import win32com.client as client
    pythoncom.CoInitialize()
    try:
        wanted = [n.lower() for n in names]
        found = {str(item.Name).lower(): str(item.Path) for item in client.Dispatch("Shell.Application").NameSpace("shell:AppsFolder").Items()
                 if str(item.Name).lower() in wanted}
        return next(("shell:AppsFolder\\" + found[n] for n in wanted if n in found), None)
    finally: pythoncom.CoUninitialize()


def resolve_launch(name):
    """Only a fixed set of installed apps can be started; never an arbitrary path."""
    for candidate in LAUNCH.get(name, []):
        if os.path.isabs(candidate):
            if os.path.exists(candidate): return candidate
        else: return candidate
    if name in START_MENU:
        entry = start_menu_entry(START_MENU[name])
        if entry: return entry
    raise ValueError("App is not installed or not launchable: " + str(name))


OWN_BAR = "Smara is controlling your PC"       # the window title set in apps/desktop/src-tauri/src/control_bar.rs


class ForegroundRequired(ValueError):
    """Window could not be brought forward; no input was sent."""


class ElementStale(ValueError):
    """The element is not what it was in the observation (gone, renamed or scrolled away); no input was sent to it."""


class OwnerMoved(ValueError):
    """The owner took the mouse while Smara was moving it; Smara let go before pressing anything."""


class Covered(ValueError):
    """Something of the same app (a panel, a pop-up) is drawn over the control, so a click there would press that instead."""


# UI Automation property and pattern numbers (UIAutomationClient.h).
CACHED_PROPERTIES = (30001, 30002, 30003, 30005, 30010, 30011, 30019, 30022)   # rectangle, process, type, name, enabled, id, password, offscreen
VALUE_PROPERTY = 30045
INVOKE, EXPAND, SELECT, TOGGLE = 10000, 10005, 10010, 10015
OWNER_MOVE_PX = 60        # further than this from where Smara just put the pointer: a hand is on the mouse
OWNER_STILL_S, OWNER_WAIT_S = 1.5, 12


ULONG_PTR = ctypes.c_size_t


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


MOVE, LDOWN, LUP, RDOWN, RUP, MDOWN, MUP, WHEEL, HWHEEL, VIRTUALDESK, ABSOLUTE = 0x1, 0x2, 0x4, 0x8, 0x10, 0x20, 0x40, 0x800, 0x1000, 0x4000, 0x8000
KEYUP, UNICODE, EXTENDEDKEY, SCANCODE = 0x2, 0x4, 0x1, 0x8


class WindowsBackend:
    def __init__(self):
        if os.name != "nt": raise RuntimeError("Windows interactive desktop required")
        import psutil
        import win32gui
        import win32process
        self.psutil, self.gui, self.proc = psutil, win32gui, win32process
        self.user32 = ctypes.windll.user32
        self.user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
        self.user32.SendInput.restype = wintypes.UINT
        try: ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except (OSError, AttributeError):
            try: self.user32.SetProcessDPIAware()
            except (OSError, AttributeError): pass
        self._cache = {}  # observation id -> {index: (UIAElementInfo, name, page rectangle or None)}
        self.sent = 0     # clicks, keys and presses really sent; unchanged after an error means nothing happened on screen
        self._left_at = None  # where Smara last left the pointer
        self.halt = None  # set by the policy layer during an action: returns True once the owner pressed Pause or Stop

    def _check_halt(self):
        if self.halt is not None and self.halt():
            raise ValueError("Stopped: the owner paused or stopped computer control")

    # ---- windows -------------------------------------------------------
    def _info(self, hwnd):
        pid = self.proc.GetWindowThreadProcessId(hwnd)[1]
        process = self.psutil.Process(pid)
        exe = process.exe()
        return {"id": str(hwnd), "handle": hwnd, "pid": pid, "created": process.create_time(), "exe": exe,
                "app": Path(exe).name.lower(), "title": self.gui.GetWindowText(hwnd)[:240], "class": self.gui.GetClassName(hwnd)}

    def _denied(self, info):
        return info["app"] in DENIED_EXES or bool(DENIED_TITLES.match(info["title"])) and info["app"] in {"explorer.exe", "securityhealthui.exe", "consent.exe"}

    def _cloaked(self, hwnd):
        value = ctypes.c_int(0)
        try: ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(value), 4)
        except OSError: return False
        return bool(value.value)

    def targets(self):
        found = []
        def visit(hwnd, _):
            try:
                if not self.gui.IsWindowVisible(hwnd) or self._cloaked(hwnd) or not self.gui.GetWindowText(hwnd): return
                if self.gui.GetWindowLong(hwnd, -20) & 0x80: return  # tool windows
                info = self._info(hwnd)
                if self._denied(info) or info["pid"] == os.getpid(): return
                left, top, right, bottom = self.gui.GetWindowRect(hwnd)
                info.update(rect=[left, top, right, bottom], minimized=bool(self.gui.IsIconic(hwnd)),
                            foreground=hwnd == self.gui.GetForegroundWindow())
                found.append(info)
            except (OSError, self.psutil.Error, Exception):
                return
        self.gui.EnumWindows(visit, None)
        return found[:60]

    def window(self, target):
        """Re-validate a previously returned window; ownership must not change."""
        hwnd = int(target["handle"])
        if not self.gui.IsWindow(hwnd): raise ValueError("Selected window closed")
        info = self._info(hwnd)
        if self._denied(info): raise ValueError("That app is never automated")
        for key in ("pid", "created", "exe"):
            if info[key] != target[key]: raise ValueError("Window/process ownership changed")
        return hwnd

    def foreground_ok(self, hwnd):
        fg = self.gui.GetForegroundWindow()
        return fg == hwnd or (fg and self.proc.GetWindowThreadProcessId(fg)[1] == self.proc.GetWindowThreadProcessId(hwnd)[1])

    def activate(self, target):
        hwnd = self.window(target)
        if self.gui.IsIconic(hwnd): self.gui.ShowWindow(hwnd, 9)
        if not self.foreground_ok(hwnd):
            fg = self.gui.GetForegroundWindow()
            mine = ctypes.windll.kernel32.GetCurrentThreadId()
            theirs = self.proc.GetWindowThreadProcessId(fg)[0] if fg else 0
            attached = bool(theirs and theirs != mine and self.user32.AttachThreadInput(mine, theirs, True))
            try:
                self.user32.BringWindowToTop(hwnd); self.user32.SetForegroundWindow(hwnd)
            finally:
                if attached: self.user32.AttachThreadInput(mine, theirs, False)
            deadline = time.monotonic() + 1.5
            while not self.foreground_ok(hwnd) and time.monotonic() < deadline: time.sleep(.05)
        if not self.foreground_ok(hwnd): raise ForegroundRequired("Windows refused to bring the window forward; no input sent")
        return hwnd

    def launch(self, path):
        os.startfile(path)  # noqa: S606 - path vetted by policy layer

    def open_url(self, url, executable=None):
        if executable:
            # The owner's own browser (its normal profile and sign-ins): the page opens as a new tab, as if they clicked a link.
            import subprocess
            subprocess.Popen([executable, url])  # noqa: S603 - fixed browser path and a public http(s) URL vetted by the policy layer
            return
        os.startfile(url)  # noqa: S606 - public http(s) URL vetted by the policy layer; the shell hands it to the default browser

    # ---- observation ---------------------------------------------------
    def _uia(self):
        from pywinauto.uia_element_info import UIAElementInfo
        return UIAElementInfo

    def _focused(self, hwnd):
        try:
            from pywinauto.uia_element_info import UIAElementInfo, IUIA
            info = UIAElementInfo(IUIA().iuia.GetFocusedElement())
            if info.element.CurrentProcessId != self.proc.GetWindowThreadProcessId(hwnd)[1]: return None
            item = self._describe(info, None, with_value=False)
        except Exception:
            return None
        if item["type"] in {"Edit", "ComboBox"}:
            inside = self._in_page(info.element, hwnd)
            if inside is not None: item["in_page"] = inside
        return item

    def _in_page(self, element, hwnd):
        """Whether an element sits inside a web page (a Document), by its parents. None when that cannot be told."""
        try:
            from pywinauto.uia_defines import IUIA
            walker = IUIA().iuia.ControlViewWalker
            for _ in range(80):
                element = walker.GetParentElement(element)
                if not element: return None
                if element.CurrentControlType == 50030: return True
                if element.CurrentNativeWindowHandle == hwnd: return False
        except Exception: pass
        return None

    def _describe(self, info, origin, with_value=True):
        r = info.rectangle
        element = info.element
        try: password = bool(element.CurrentIsPassword)
        except Exception: password = False
        name = (info.name or "")[:200]
        auto_id = (info.automation_id or "")[:100]
        item = {"type": info.control_type, "name": name, "automation_id": auto_id, "enabled": bool(info.enabled), "password": password,
                "sensitive": password or bool(SENSITIVE_FIELD.search(name + " " + auto_id)),
                "rect": [r.left, r.top, r.right, r.bottom]}
        if origin: item["rel"] = [r.left - origin[0], r.top - origin[1], r.right - origin[0], r.bottom - origin[1]]
        if with_value and info.control_type in {"Edit", "Document", "ComboBox", "DataItem", "Text"} and not item["sensitive"]:
            try:
                from pywinauto.controls.uiawrapper import UIAWrapper
                wrapper = UIAWrapper(info)
                value = wrapper.iface_value.CurrentValue if info.control_type != "Document" else wrapper.iface_text.DocumentRange.GetText(2000)
                item["value"] = (value or "")[:500]
            except Exception: pass
        return item

    def _children(self, element, request):
        """One call brings every child with the properties a look needs, instead of one call per property."""
        from pywinauto.uia_defines import IUIA
        found = element.FindAllBuildCache(2, IUIA().true_condition, request)
        return [found.GetElement(i) for i in range(found.Length)] if found else []

    def _read(self, element, origin):
        """One element as the rest of Smara sees it, from its cached properties. A secret field's value is never asked for."""
        from pywinauto.uia_defines import IUIA
        r = element.CachedBoundingRectangle
        name, auto_id, password = (element.CachedName or "")[:200], (element.CachedAutomationId or "")[:100], bool(element.CachedIsPassword)
        kind = IUIA().known_control_type_ids.get(element.CachedControlType, "Custom")
        item = {"type": kind, "name": name, "automation_id": auto_id, "enabled": bool(element.CachedIsEnabled), "password": password,
                "sensitive": password or bool(SENSITIVE_FIELD.search(name + " " + auto_id)),
                "rect": [r.left, r.top, r.right, r.bottom],
                "rel": [r.left - origin[0], r.top - origin[1], r.right - origin[0], r.bottom - origin[1]]}
        if kind in {"Edit", "Document", "ComboBox", "DataItem", "Text"} and not item["sensitive"]:
            try:
                if kind == "Document":
                    from pywinauto.controls.uiawrapper import UIAWrapper
                    value = UIAWrapper(self._uia()(element)).iface_text.DocumentRange.GetText(2000)
                    item["value"] = (value or "")[:500]
                else:
                    item["value"] = str(element.GetCurrentPropertyValue(VALUE_PROPERTY) or "")[:500]
            except Exception: pass
        return item

    def observe(self, target, observation_id, screenshot=True, text=True, max_elements=400):
        hwnd = self.activate(target)
        UIAElementInfo = self._uia()
        left, top, right, bottom = self.gui.GetWindowRect(hwnd)
        elements, handles, visited = [], {}, 0
        if text:
            from pywinauto.uia_defines import IUIA
            request = IUIA().iuia.CreateCacheRequest()
            for number in CACHED_PROPERTIES: request.AddProperty(number)
            # Read level by level, so a cut-off long page still shows the window's own controls; each element keeps its place in
            # the window's outline (`order`) so the list can be read top to bottom, a card's words under the card.
            queue = [(IUIA().iuia.ElementFromHandle(hwnd), 0, None, [])]
            while queue and len(elements) < max_elements and visited < 2500:
                node, depth, page, path = queue.pop(0)
                try: children = self._children(node, request)
                except Exception: continue
                for position, child in enumerate(children):
                    visited += 1
                    try:
                        if child.CachedIsOffscreen: continue
                        item = self._read(child, (left, top))
                    except Exception: continue
                    r = item["rect"]
                    if r[2] <= r[0] or r[3] <= r[1]: continue
                    item["depth"] = depth; item["order"] = path + [position]
                    if item["type"] in {"Edit", "ComboBox"}: item["in_page"] = page is not None
                    interesting = item["type"] not in {"Pane", "Group", "Custom", "Image", "Separator"} or item["name"]
                    if interesting and len(elements) < max_elements:
                        item["index"] = len(elements); handles[item["index"]] = (UIAElementInfo(child), item["name"], page); elements.append(item)
                    queue.append((child, depth + 1, page or (r if item["type"] == "Document" else None), item["order"]))
        image, capture = (self._capture(hwnd, (left, top, right, bottom)) if screenshot else (None, None))
        shown = self.foreground_ok(hwnd)
        fingerprint = hashlib.sha256(repr([(e["type"], e["name"], e.get("value", "")) for e in elements]).encode()).hexdigest()
        self._cache[observation_id] = handles
        for old in list(self._cache)[:-3]: self._cache.pop(old, None)
        return {"elements": elements, "focused": self._focused(hwnd), "image": image, "capture": capture, "fingerprint": fingerprint,
                "rect": [left, top, right, bottom], "title": self.gui.GetWindowText(hwnd), "foreground": bool(shown),
                "truncated": bool(len(elements) >= max_elements or visited >= 2500)}

    def _drawn_part(self, hwnd):
        """How much of its on-screen size an app draws itself at: under 1 for an older app that Windows enlarges on a scaled display
        (96 of 120 at 125%). Its picture comes back in the small size, in the top left corner."""
        try:
            own = int(self.user32.GetDpiForWindow(hwnd))
            monitor = self.user32.MonitorFromWindow
            monitor.restype = ctypes.c_void_p
            x, y = wintypes.UINT(), wintypes.UINT()
            ctypes.windll.shcore.GetDpiForMonitor(ctypes.c_void_p(monitor(hwnd, 2)), 0, ctypes.byref(x), ctypes.byref(y))
            return own / x.value if own and x.value and own < x.value else 1
        except (OSError, AttributeError): return 1

    def _capture(self, hwnd, rect):
        from PIL import Image, ImageGrab
        import win32ui
        left, top, right, bottom = rect
        width, height = right - left, bottom - top
        if width < 1 or height < 1 or width * height > 16_000_000: raise ValueError("Window capture bounds unsupported")
        dc = self.gui.GetWindowDC(hwnd)
        source = win32ui.CreateDCFromHandle(dc); memory = source.CreateCompatibleDC()
        bitmap = win32ui.CreateBitmap(); bitmap.CreateCompatibleBitmap(source, width, height)
        previous = memory.SelectObject(bitmap)
        image, mode = None, "window"
        try:
            if self.user32.PrintWindow(hwnd, memory.GetSafeHdc(), 2):
                image = Image.frombuffer("RGB", (width, height), bitmap.GetBitmapBits(True), "raw", "BGRX", 0, 1).copy()
                part = self._drawn_part(hwnd)
                if part < 1:          # bring the picture to the size the window has on screen, so places on it are places to click
                    image = image.crop((0, 0, max(1, round(width * part)), max(1, round(height * part)))).resize((width, height), Image.LANCZOS)
        finally:
            memory.SelectObject(previous)
            self.gui.DeleteObject(bitmap.GetHandle()); memory.DeleteDC(); source.DeleteDC(); self.gui.ReleaseDC(hwnd, dc)
        if image is None or image.getbbox() is None:
            # GPU-composited windows render black through PrintWindow. The window is
            # foreground at this point, so a screen crop is what the user sees,
            # but it may include overlays from other apps; flagged to the model.
            image, mode = ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True), "screen-crop"
        stream = io.BytesIO(); image.save(stream, format="PNG")
        if len(stream.getvalue()) > 10 * 1024 * 1024: raise ValueError("Screenshot exceeds 10 MB")
        return stream.getvalue(), mode

    # ---- input ----------------------------------------------------------
    def _send(self, *inputs):
        array = (INPUT * len(inputs))(*inputs)
        if any(i.type == 1 or i.u.mi.dwFlags & ~(MOVE | ABSOLUTE | VIRTUALDESK) for i in inputs): self.sent += 1
        if self.user32.SendInput(len(inputs), array, ctypes.sizeof(INPUT)) != len(inputs): raise OSError("SendInput was blocked")

    def _mouse(self, flags, x=0, y=0, data=0):
        return INPUT(0, _INPUTUNION(mi=MOUSEINPUT(x, y, data & 0xFFFFFFFF, flags, 0, 0)))

    def _key(self, vk=0, flags=0, scan=0):
        return INPUT(1, _INPUTUNION(ki=KEYBDINPUT(vk, scan, flags, 0, 0)))

    def _norm(self, x, y):
        vx, vy = self.user32.GetSystemMetrics(76), self.user32.GetSystemMetrics(77)
        vw, vh = max(self.user32.GetSystemMetrics(78), 2), max(self.user32.GetSystemMetrics(79), 2)
        return int((x - vx) * 65535 / (vw - 1)), int((y - vy) * 65535 / (vh - 1))

    def _pointer(self):
        point = wintypes.POINT(); self.user32.GetCursorPos(ctypes.byref(point))
        return point.x, point.y

    def wait_for_owner(self):
        """The owner's hand on the mouse comes first: wait until it has been still for a moment. True when Smara had to wait."""
        last = self._pointer()
        if self._left_at and abs(last[0] - self._left_at[0]) <= 6 and abs(last[1] - self._left_at[1]) <= 6: return False
        began = still = time.monotonic(); moving = False
        while True:
            time.sleep(.05); here = self._pointer()
            if abs(here[0] - last[0]) > 2 or abs(here[1] - last[1]) > 2: moving, still = True, time.monotonic()
            last = here
            if time.monotonic() - still >= (OWNER_STILL_S if moving else .2): return moving
            if time.monotonic() - began > OWNER_WAIT_S:
                raise OwnerMoved("The owner is using the mouse right now, so nothing was done. Wait for them, then observe again")

    def _move_to(self, x, y, steps=14):
        """Real pointer travel: interpolated absolute moves with ease-out. A hand on the mouse stops it."""
        from_x, from_y = self._pointer(); put, off = None, 0
        for step in range(1, steps + 1):
            t = step / steps; t = 1 - (1 - t) ** 2
            if step % 4 == 1: self._check_halt()
            if put:
                here = self._pointer()
                off = off + 1 if max(abs(here[0] - put[0]), abs(here[1] - put[1])) > OWNER_MOVE_PX else 0
                if off >= 2: raise OwnerMoved("The owner moved the mouse, so Smara let go before pressing anything. Observe again")
            put = (from_x + (x - from_x) * t, from_y + (y - from_y) * t)
            self._send(self._mouse(MOVE | ABSOLUTE | VIRTUALDESK, *self._norm(*put))); time.sleep(.008)
        self._left_at = (int(x), int(y))

    def _over(self, hwnd, x, y):
        """The other program's window that lies on top at this point, described for the model; None when the point is free."""
        under = self.user32.WindowFromPoint(wintypes.POINT(int(x), int(y)))
        if not under: return "nothing (the point is off the screen)"
        if self.proc.GetWindowThreadProcessId(under)[1] == self.proc.GetWindowThreadProcessId(hwnd)[1]: return None
        try:
            top = self.gui.GetAncestor(under, 2)
            info = self._info(top)
            return f"“{info['title'][:60]}” ({info['app']})" if info["title"] else info["app"]
        except Exception: return "another window"

    def read_words(self, picture):
        """The words on a picture of a window, read by Windows on this PC (see native_ocr)."""
        from .native_ocr import read
        return read(picture)

    def _bar_aside(self, x, y):
        """Smara's own "is controlling your PC" bar must not sit on what Smara has to click: it goes to the other edge of the screen,
        still on top with its Stop button. 20 Dec 2026: it covered the top of a page. True when it moved."""
        try:
            import win32api
            bar = self.gui.GetAncestor(self.user32.WindowFromPoint(wintypes.POINT(int(x), int(y))), 2)
            if self.gui.GetWindowText(bar) != OWN_BAR or not self._info(bar)["app"].startswith("smara"): return False
            left, top, right, bottom = self.gui.GetWindowRect(bar)
            area = win32api.GetMonitorInfo(win32api.MonitorFromPoint((int(x), int(y)), 2))["Work"]
            at_top = (top + bottom) // 2 < (area[1] + area[3]) // 2
            self.gui.SetWindowPos(bar, 0, left, area[3] - (bottom - top) - 8 if at_top else area[1] + 8, 0, 0, 0x0001 | 0x0004 | 0x0010)
            time.sleep(.05)
            return True
        except Exception: return False

    def _assert_target_point(self, hwnd, x, y):
        over = self._over(hwnd, x, y)
        if over and self._bar_aside(x, y): over = self._over(hwnd, x, y)
        if over:
            raise ForegroundRequired(f"That point is covered by {over}, so nothing was clicked. Use the element's index instead of a point, "
                                     "or scroll or move so it is clear of that window")

    def _absolute(self, target, x, y):
        hwnd = self.activate(target)
        left, top, right, bottom = self.gui.GetWindowRect(hwnd)
        if not (0 <= x <= right - left and 0 <= y <= bottom - top): raise ValueError("Coordinate is outside the window")
        self._assert_target_point(hwnd, left + x, top + y)
        return hwnd, left + x, top + y

    def click(self, target, x, y, button="left", count=1):
        hwnd, sx, sy = self._absolute(target, x, y)
        self._move_to(sx, sy)
        down, up = {"left": (LDOWN, LUP), "right": (RDOWN, RUP), "middle": (MDOWN, MUP)}[button]
        for _ in range(count):
            self._send(self._mouse(down)); time.sleep(.03); self._send(self._mouse(up)); time.sleep(.05)

    def click_element(self, target, observation_id, index, expected_rect, button="left", count=1):
        """Click an element where it is now. The handle is the same element the owner and the model saw, so moving a little is fine;
        a changed name or a vanished element is not."""
        element = self._element(observation_id, index)
        hwnd = self.activate(target)
        page = self._cache[observation_id][index][2]
        before = None
        for _ in range(10):      # let an opening menu or a scrolling page come to rest
            r = element.rectangle; rect = (r.left, r.top, r.right, r.bottom)
            if rect == before: break
            before = rect; time.sleep(.04)
        window = self.gui.GetWindowRect(hwnd)
        points = self._points(rect, window, page)
        if not points: raise ElementStale("Element is scrolled out of view; scroll to it and re-observe")
        if self._over(hwnd, *points[0]): self._bar_aside(*points[0])
        free = [p for p in points if self._over(hwnd, *p) is None]
        if not free:
            how = self._press(hwnd, element) if button == "left" and count == 1 else None
            if how: return how
            self._assert_target_point(hwnd, *points[0])
        place, over = None, []
        for point in free:
            hit = self._hit(element, *point)
            if hit is True: place = point; break
            over.append(hit)
        if place is None:
            # 31 Dec 2026: Instagram's search panel lay over the first reel; the tree still listed the reel, and three clicks on it
            # pressed the panel. When every place is plainly something else, say what it is instead of clicking it.
            if over and all(isinstance(o, str) for o in over):
                raise Covered(f"That control is under {over[0]}, drawn over it where it would be clicked. Close that first "
                              "(often Escape or its Close button), then observe again.")
            place = free[0]
        x, y = place
        self.click(target, x - window[0], y - window[1], button=button, count=count)

    @staticmethod
    def _points(rect, window, page):
        """Places to click, the middle of the visible part first. A long text box runs on below the page it is in."""
        areas = [rect, window] + ([page] if page else [])
        left, top = max(a[0] for a in areas), max(a[1] for a in areas)
        right, bottom = min(a[2] for a in areas), min(a[3] for a in areas)
        if right <= left or bottom <= top: return []
        at = lambda fx, fy: (int(left + (right - left) * fx), int(top + (bottom - top) * fy))
        return [at(.5, .5)] + [at(fx, fy) for fy in (.5, .2, .8) for fx in (.5, .15, .85) if (fx, fy) != (.5, .5)]

    def _hit(self, element, x, y):
        """What a click here reaches: True for this element (or a part drawn inside it); a short description of the other control of
        this window that is on top; None when that cannot be told (the page does not answer, or the answer is a container of it)."""
        try:
            from pywinauto.uia_defines import IUIA
            uia = IUIA().iuia
            hit = uia.ElementFromPoint(wintypes.POINT(x, y))
            if not hit: return None
            walker, live = uia.ControlViewWalker, element.element
            node = hit
            for _ in range(25):
                if not node: break
                if uia.CompareElements(node, live): return True
                node = walker.GetParentElement(node)
            node = live
            for _ in range(25):                     # the page answered with something that holds the control: no answer
                node = walker.GetParentElement(node)
                if not node: break
                if uia.CompareElements(node, hit): return None
            if hit.CurrentProcessId != live.CurrentProcessId: return None     # another program's window: _over tells that
            r, own = hit.CurrentBoundingRectangle, live.CurrentBoundingRectangle
            if r.left >= own.left - 4 and r.top >= own.top - 4 and r.right <= own.right + 4 and r.bottom <= own.bottom + 4: return True
            kind = IUIA().known_control_type_ids.get(hit.CurrentControlType, "Custom")
            name = " ".join((hit.CurrentName or "").split())[:60]
            return f'{kind} "{name}"' if name else f"an unnamed {kind}"
        except Exception:
            return None

    def _press(self, hwnd, element):
        """Use a control that another window covers the way Windows itself offers (no pointer). None when it has no such way."""
        if not self.user32.IsWindowEnabled(hwnd):
            raise ForegroundRequired("A dialog of this app is open and blocks this window: call computer_windows and observe the dialog")
        from pywinauto.uia_defines import IUIA
        module, live = IUIA().UIA_dll, element.element
        for number, interface, name in ((INVOKE, "IUIAutomationInvokePattern", "Invoke"), (TOGGLE, "IUIAutomationTogglePattern", "Toggle"),
                                        (SELECT, "IUIAutomationSelectionItemPattern", "Select"), (EXPAND, "IUIAutomationExpandCollapsePattern", "")):
            try:
                pattern = live.GetCurrentPattern(number)
                pattern = pattern.QueryInterface(getattr(module, interface)) if pattern else None
            except Exception: pattern = None
            if not pattern: continue
            self.sent += 1
            getattr(pattern, name or ("Expand" if pattern.CurrentExpandCollapseState == 0 else "Collapse"))()
            return "pressed"
        if element.control_type in {"Edit", "ComboBox", "Document"}:
            live.SetFocus()
            return "focused"
        return None

    def focus_element(self, target, observation_id, index):
        self.activate(target)
        element = self._element(observation_id, index)
        try: element.element.SetFocus()
        except Exception: raise ValueError("That element cannot take the keyboard; click it first, then send only key") from None

    def rect(self, target):
        return list(self.gui.GetWindowRect(self.window(target)))

    def _element(self, observation_id, index, writing=False):
        element, name, _ = self._cache.get(observation_id, {}).get(index) or (None, None, None)
        if element is None: raise ElementStale("Unknown element index for that observation")
        try:
            if element.element.CurrentIsOffscreen: raise ElementStale("Element is no longer visible; re-observe")
            if writing and bool(element.element.CurrentIsPassword): raise ValueError("Password fields are never written")
            if (element.element.CurrentName or "")[:200] != name: raise ElementStale("Element says something else now; re-observe")
        except ValueError: raise
        except Exception: raise ElementStale("Element is gone; re-observe") from None
        return element

    def type_text(self, target, text, permitted=lambda: True, check_focus=None):
        self.activate(target)
        for chunk_start in range(0, len(text), 40):
            if not permitted(): raise ValueError("Computer control revoked or expired")
            if check_focus: check_focus()
            if not self.foreground_ok(self.window(target)): raise ForegroundRequired("Focus left the target window; typing stopped")
            for n, ch in enumerate(text[chunk_start:chunk_start + 40]):
                if n % 5 == 0: self._check_halt()
                self._type_char(ch)
            time.sleep(.02)

    def _type_char(self, ch):
        if ch == "\n": return self._chord([], 0x0D)
        if ch == "\t": return self._chord([], 0x09)
        mapped = self.user32.VkKeyScanW(ord(ch)) if ord(ch) < 0x10000 else -1
        vk, shift = (mapped & 0xFF, (mapped >> 8) & 1) if mapped != -1 and not (mapped >> 8) & 6 else (None, 0)
        if vk is None or vk == 0xFF:
            code = ord(ch)
            units = [code] if code < 0x10000 else [0xD800 + ((code - 0x10000) >> 10), 0xDC00 + ((code - 0x10000) & 0x3FF)]
            for unit in units: self._send(self._key(0, UNICODE, unit), self._key(0, UNICODE | KEYUP, unit))
            return
        self._chord([0x10] if shift else [], vk)

    def _chord(self, mods, vk):
        down = []
        try:
            for m in mods: self._send(self._key(m, 0, self.user32.MapVirtualKeyW(m, 0))); down.append(m)
            flags = EXTENDEDKEY if vk in EXTENDED else 0
            scan = self.user32.MapVirtualKeyW(vk, 0)
            self._send(self._key(vk, flags, scan)); time.sleep(.012); self._send(self._key(vk, flags | KEYUP, scan))
        finally:
            for m in reversed(down): self._send(self._key(m, KEYUP, self.user32.MapVirtualKeyW(m, 0)))

    def press_key(self, target, chord):
        mods, vk = parse_chord(chord)
        self.activate(target)
        self._chord(mods, vk)

    def scroll(self, target, x, y, dx, dy):
        hwnd, sx, sy = self._absolute(target, x, y)
        self._move_to(sx, sy, steps=8)
        if dy: self._send(self._mouse(WHEEL, data=-int(round(dy / 120)) * 120 or (-120 if dy > 0 else 120)))
        if dx: self._send(self._mouse(HWHEEL, data=int(round(dx / 120)) * 120 or (120 if dx > 0 else -120)))

    def drag(self, target, x1, y1, x2, y2):
        hwnd, sx, sy = self._absolute(target, x1, y1)
        left, top = self.gui.GetWindowRect(hwnd)[:2]
        if not (0 <= x2 <= self.gui.GetWindowRect(hwnd)[2] - left and 0 <= y2 <= self.gui.GetWindowRect(hwnd)[3] - top): raise ValueError("Drag end is outside the window")
        self._move_to(sx, sy)
        self._send(self._mouse(LDOWN)); time.sleep(.08)
        try: self._move_to(left + x2, top + y2, steps=24)
        finally: time.sleep(.05); self._send(self._mouse(LUP))

    def set_value(self, target, observation_id, index, value):
        self.activate(target)
        element = self._element(observation_id, index, writing=True)
        from pywinauto.controls.uiawrapper import UIAWrapper
        wrapper = UIAWrapper(element)
        if element.control_type not in {"Edit", "Document", "ComboBox", "DataItem", "Text"}: raise ValueError("Element is not editable")
        try: box = wrapper.iface_value
        except Exception: raise ValueError("This box does not take set_value; use type_text with the same element_index") from None
        if box.CurrentIsReadOnly: raise ValueError("Element is read-only")
        self.sent += 1
        box.SetValue(value)

    def focused(self, target):
        return self._focused(self.window(target))
