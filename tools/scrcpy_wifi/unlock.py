"""Розблокування телефону з ПК через ADB: екран -> свайп -> PIN або графічний ключ.

Графічний ключ — рядок цифр 1..9 (точки як на клавіатурі телефону: 123 / 456 / 789),
його намальовано мишкою у вікні. Де сітка на телефоні: калібрування (користувач
торкається точок 1 і 9, ми читаємо getevent) -> uiautomator (AOSP lockPatternView;
Samsung One UI його ховає) -> типове розташування.

PIN зберігається в build/unlock.json, на Windows зашифрований DPAPI (розшифрувати
може лише цей акаунт Windows на цьому ПК). На Linux/macOS DPAPI нема — файл
отримує права 0600, а PIN лежить у base64 (не шифрування, лише не відкритим текстом).

Обмеження Android: після перезавантаження телефону ADB не працює, поки PIN
не введено на самому телефоні, тож перший раз після ребуту — руками.
"""
import base64
import json
import os
import re
import subprocess
import threading
import time

from .common import ROOT, write_private

STATE_DIR = ROOT / "build"
PIN_FILE = STATE_DIR / "unlock.json"
_lock = threading.Lock()


# ---------------- шифрування (DPAPI на Windows) ----------------

def _dpapi(data, protect):
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    buf = ctypes.create_string_buffer(data, len(data))
    src = BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    dst = BLOB()
    crypt32 = ctypes.windll.crypt32
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    # 0x1 = CRYPTPROTECT_UI_FORBIDDEN
    if not fn(ctypes.byref(src), None, None, None, None, 0x1, ctypes.byref(dst)):
        raise OSError("DPAPI failed")
    try:
        return ctypes.string_at(dst.pbData, dst.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(dst.pbData)


def _encode(pin, kind="pin"):
    raw = pin.encode("utf-8")
    if os.name == "nt":
        return {"v": base64.b64encode(_dpapi(raw, True)).decode(), "dpapi": True, "kind": kind}
    return {"v": base64.b64encode(raw).decode(), "dpapi": False, "kind": kind}


def _decode(entry):
    raw = base64.b64decode(entry["v"])
    if entry.get("dpapi"):
        raw = _dpapi(raw, False)
    return raw.decode("utf-8")


def _read():
    try:
        data = json.loads(PIN_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write(data):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    write_private(PIN_FILE, json.dumps(data, indent=1))


def save_pin(ip, pin, kind="pin", phone=""):
    """phone — серійний номер телефону (phone_serial): PIN дістанеться лише йому."""
    with _lock:
        data = _read()
        data[ip] = _encode(pin, kind)
        if phone:
            data[ip]["phone"] = phone
        _write(data)


def bind_to_phone(ip, phone):
    """Лишити під адресою ip запис саме цього телефону (phone — серійний номер).

    Адреси роздає роутер: на старій IP може опинитись інший телефон, і чужий PIN
    з'їв би його спроби розблокування. Запис іншого телефону відкладаємо, а запис
    цього, збережений під іншою адресою, переносимо сюди. Старі записи без номера
    лишаються за IP, поки перше вдале розблокування не прив'яже їх до телефону. -> чи щось змінилось."""
    if not phone:
        return False
    with _lock:
        data = _read()

        def move(src, dst):
            data[dst] = data.pop(src)
            grids = data.get("_grid", {})
            if src in grids:
                grids[dst] = grids.pop(src)

        owner = data.get(ip, {}).get("phone", "")
        if ip in data and owner in ("", phone):
            return False
        mine = next((k for k, e in data.items()
                     if k != "_grid" and isinstance(e, dict) and e.get("phone") == phone), None)
        if ip in data:
            move(ip, f"phone:{owner}")
        elif mine is None:
            return False
        if mine is not None:
            move(mine, ip)
        _write(data)
        return True


def bound_phone(ip):
    """Серійний номер телефону, до якого прив'язано запис ('' — запис старий або його нема)."""
    with _lock:
        return _read().get(ip, {}).get("phone", "")


def has_any_secret():
    with _lock:
        return any(k != "_grid" for k in _read())


def load_secret(ip):
    """(значення, 'pin'|'pattern') або ('', 'pin') якщо нічого нема."""
    with _lock:
        entry = _read().get(ip)
    if not entry:
        return "", "pin"
    try:
        return _decode(entry), entry.get("kind", "pin")
    except Exception:
        return "", "pin"  # інший акаунт Windows / зіпсований запис — спитаємо знову


def load_pin(ip):
    return load_secret(ip)[0]


def forget_pin(ip):
    with _lock:
        data = _read()
        if data.pop(ip, None) is not None:
            _write(data)


def has_pin(ip):
    with _lock:
        return ip in _read()


def stored_kind(ip):
    """Тип збереженого розблокування без розшифрування ('' якщо нічого)."""
    with _lock:
        entry = _read().get(ip)
    return entry.get("kind", "pin") if isinstance(entry, dict) else ""


def save_grid(ip, bounds):
    with _lock:
        data = _read()
        data.setdefault("_grid", {})[ip] = list(bounds)
        _write(data)


def load_grid(ip):
    with _lock:
        g = _read().get("_grid", {}).get(ip)
    return tuple(g) if isinstance(g, list) and len(g) == 4 else None


def forget_grid(ip):
    with _lock:
        data = _read()
        if data.get("_grid", {}).pop(ip, None) is not None:
            _write(data)


# ---------------- стан телефону ----------------

def _sh(serial, args, timeout=8):
    """adb -s serial shell <args> -> (ok, stdout). Вивід не логуємо: там може бути PIN."""
    try:
        r = subprocess.run(["adb", "-s", serial, "shell"] + args, capture_output=True,
                           text=True, timeout=timeout, encoding="utf-8", errors="replace")
        return r.returncode == 0, r.stdout or ""
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False, ""


def phone_serial(serial):
    """Серійний номер самого телефону (не змінюється разом з IP); "" — не прочитався."""
    ok, out = _sh(serial, ["getprop", "ro.serialno"])
    out = out.strip()
    return out if ok and out != "unknown" else ""


_LOCKED_MARKERS = ("mShowingLockscreen=true", "mDreamingLockscreen=true",
                   "isKeyguardShowing=true", "mKeyguardShowing=true")
_UNLOCKED_MARKERS = ("mShowingLockscreen=false", "mDreamingLockscreen=false",
                     "isKeyguardShowing=false", "mKeyguardShowing=false")


def parse_locked(window_dump, idle_dump=""):
    """True/False — заблоковано чи ні, None — не вдалося визначити."""
    if any(m in window_dump for m in _LOCKED_MARKERS) or "mScreenLocked=true" in idle_dump:
        return True
    if any(m in window_dump for m in _UNLOCKED_MARKERS) or "mScreenLocked=false" in idle_dump:
        return False
    return None


def is_locked(serial):
    _, win = _sh(serial, ["dumpsys", "window", "policy"])
    if not any(m.split("=")[0] in win for m in _LOCKED_MARKERS):
        _, win = _sh(serial, ["dumpsys", "window"], timeout=12)
    _, idle = _sh(serial, ["dumpsys", "deviceidle"])
    return parse_locked(win, idle)


def parse_screen_size(wm_output):
    """'Physical size: 1080x2400' (+ можливо 'Override size: ...') -> (w, h)."""
    sizes = re.findall(r"(\d+)x(\d+)", wm_output or "")
    if not sizes:
        return 1080, 2340
    w, h = sizes[-1]  # Override, якщо є, іде останнім і він діє
    return int(w), int(h)


def escape_for_input(pin):
    """Текст для `input text` у віддаленому sh: пробіл -> %s, решта в одинарних лапках.

    `input text` знає лише одну заміну: '%s' -> пробіл. Іншого екранування нема
    ('\\%' набрало б зворотну скісну), тому '%' лишаємо як є; буквальне '%s' з
    пароля розбиває input_text_chunks.
    """
    return "'" + pin.replace(" ", "%s").replace("'", "'\\''") + "'"


def input_text_chunks(pin):
    """Пароль -> частини для окремих `input text`, щоб буквальне '%s' не стало пробілом:
    'a%sb' -> ['a%', 'sb'] (кожна частина вже екранована)."""
    parts = pin.split("%s")
    chunks = [p + "%" for p in parts[:-1]]
    chunks[1:] = ["s" + c for c in chunks[1:]]
    last = ("s" if len(parts) > 1 else "") + parts[-1]
    chunks.append(last)
    return [escape_for_input(c) for c in chunks if c]


def valid_pin(pin):
    return bool(pin) and len(pin) <= 64 and pin.isprintable()


KINDS = ("pin", "password", "pattern", "swipe")


def valid_secret(kind, value):
    """PIN — 4..16 цифр, пароль — будь-який друкований текст, ключ — 4..9 точок, свайп — нічого."""
    if kind == "swipe":
        return True
    if kind == "pin":
        return value.isdigit() and 4 <= len(value) <= 16
    if kind == "pattern":
        return valid_pattern(value)
    return valid_pin(value)


def valid_pattern(seq):
    """Ключ: 4..9 різних точок 1..9."""
    return (4 <= len(seq) <= 9 and all(c in "123456789" for c in seq)
            and len(set(seq)) == len(seq))


_BOUNDS_RE = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")


def parse_pattern_bounds(xml):
    """Межі сітки ключа з uiautomator dump -> (x1, y1, x2, y2) або None."""
    for m in re.finditer(r"<node [^>]*>", xml or ""):
        node = m.group(0)
        if re.search(r'resource-id="[^"]*(lockPatternView|lock_pattern_view|lockPattern)"', node,
                     re.IGNORECASE):
            b = re.search(r'bounds="([^"]+)"', node)
            bm = _BOUNDS_RE.search(b.group(1)) if b else None
            if bm:
                x1, y1, x2, y2 = map(int, bm.groups())
                if x2 - x1 > 100 and y2 - y1 > 100:
                    return x1, y1, x2, y2
    return None


def default_pattern_bounds(w, h):
    """Типове місце сітки: квадрат ~75% ширини, центр на 60% висоти
    (заміряно на One UI, Galaxy A34: точки 1 і 9 ~ (260,1150) і (820,1660) при 1080x2340)."""
    size = int(w * 0.75)
    cx, cy = w // 2, int(h * 0.60)
    return cx - size // 2, cy - size // 2, cx + size // 2, cy + size // 2


def pattern_points(seq, bounds):
    """Цифри 1..9 -> центри клітинок сітки 3x3 у межах bounds."""
    x1, y1, x2, y2 = bounds
    side = min(x2 - x1, y2 - y1)  # сітка квадратна, по центру view
    ox, oy = x1 + (x2 - x1 - side) // 2, y1 + (y2 - y1 - side) // 2
    pts = []
    for c in seq:
        i = int(c) - 1
        row, col = divmod(i, 3)
        pts.append((ox + side * (2 * col + 1) // 6, oy + side * (2 * row + 1) // 6))
    return pts


def pattern_script(points, steps=3):
    """Одна команда sh: DOWN, плавні MOVE між точками, UP."""
    cmds = [f"input motionevent DOWN {points[0][0]} {points[0][1]}"]
    for (ax, ay), (bx, by) in zip(points, points[1:]):
        for k in range(1, steps + 1):
            x = ax + (bx - ax) * k // steps
            y = ay + (by - ay) * k // steps
            cmds.append(f"input motionevent MOVE {x} {y}")
    cmds.append(f"input motionevent UP {points[-1][0]} {points[-1][1]}")
    return ";".join(cmds)


def find_pattern_bounds(serial, w, h, ip=""):
    grid = load_grid(ip) if ip else None
    if grid:
        return grid
    _, xml = _sh(serial, ["uiautomator", "dump", "/dev/tty"], timeout=15)
    return parse_pattern_bounds(xml) or default_pattern_bounds(w, h)


# ---------------- калібрування сітки ключа ----------------

def parse_touch_ranges(getevent_lp):
    """`getevent -lp` -> {'/dev/input/eventN': (max_x, max_y)} для сенсорних екранів."""
    ranges, dev, mx = {}, None, None
    for line in (getevent_lp or "").splitlines():
        m = re.match(r"add device \d+: (\S+)", line)
        if m:
            dev, mx = m.group(1), None
            continue
        m = re.search(r"ABS_MT_POSITION_([XY])\s*:.*max (\d+)", line)
        if m and dev:
            if m.group(1) == "X":
                mx = int(m.group(2))
            elif mx:
                ranges[dev] = (mx, int(m.group(2)))
    return ranges


def taps_from_getevent(lines, ranges, w, h, max_move=80):
    """Рядки `getevent -l` -> список дотиків (x, y) у пікселях екрана.

    Свайпи (рух більше max_move) відкидаємо — це відкриття сітки, а не дотик до точки."""
    taps, pts, cur = [], [], {}
    for line in lines:
        m = re.match(r"(\S+): \S+\s+(\S+)\s+(\S+)", line.strip())
        if not m:
            continue
        dev, code, val = m.groups()
        if code in ("ABS_MT_POSITION_X", "ABS_MT_POSITION_Y") and dev in ranges:
            mx, my = ranges[dev]
            v = int(val, 16)
            if code.endswith("X"):
                cur["x"] = v * (w - 1) / max(mx, 1)
            else:
                cur["y"] = v * (h - 1) / max(my, 1)
            if "x" in cur and "y" in cur:
                pts.append((cur["x"], cur["y"]))
        elif code == "BTN_TOUCH" and val == "DOWN":
            pts, cur = [], {}
        elif code == "BTN_TOUCH" and val == "UP":
            if pts:
                xs, ys = [p[0] for p in pts], [p[1] for p in pts]
                if max(xs) - min(xs) <= max_move and max(ys) - min(ys) <= max_move:
                    taps.append((int(sorted(xs)[len(xs) // 2]), int(sorted(ys)[len(ys) // 2])))
            pts = []
    return taps


def grid_from_corner_taps(p1, p9):
    """Центри точок 1 і 9 -> межі квадратної сітки 3x3 або None, якщо дотики не схожі на кути."""
    (x1, y1), (x9, y9) = p1, p9
    step = ((x9 - x1) + (y9 - y1)) / 4  # відстань між сусідніми точками
    if x9 - x1 < 120 or y9 - y1 < 120 or step < 60:
        return None
    cx, cy = (x1 + x9) / 2, (y1 + y9) / 2
    half = step * 1.5
    return int(cx - half), int(cy - half), int(cx + half), int(cy + half)


def calibrate(serial, ip, timeout=40.0):
    """Розбудити, відкрити сітку, чекати 2 дотики (точка 1, потім 9). -> межі або None."""
    _, lp = _sh(serial, ["getevent", "-lp"])
    ranges = parse_touch_ranges(lp)
    if not ranges:
        return None
    _, wm = _sh(serial, ["wm", "size"])
    w, h = parse_screen_size(wm)
    _sh(serial, ["input", "keyevent", "KEYCODE_WAKEUP"])
    time.sleep(0.4)
    _sh(serial, ["input", "swipe", str(w // 2), str(int(h * 0.85)), str(w // 2), str(int(h * 0.30)), "250"])
    try:
        proc = subprocess.Popen(["adb", "-s", serial, "shell", "getevent", "-l"],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return None
    lines, deadline = [], time.time() + timeout
    timer = threading.Timer(timeout, proc.kill)
    timer.start()
    try:
        for line in proc.stdout:
            lines.append(line)
            if "BTN_TOUCH" in line and "UP" in line:
                if len(taps_from_getevent(lines, ranges, w, h)) >= 2:
                    break
            if time.time() > deadline:
                break
    finally:
        timer.cancel()
        proc.kill()
    taps = taps_from_getevent(lines, ranges, w, h)
    if len(taps) < 2:
        return None
    bounds = grid_from_corner_taps(taps[0], taps[1])
    if bounds:
        save_grid(ip, bounds)
    return bounds


# ---------------- розблокування ----------------

def test_grid(serial, ip=""):
    """Перевірка сітки: відкрити ключ і торкнутись ЦЕНТРАЛЬНОЇ точки (5).

    Ключ з однієї точки Android не рахує як спробу, а користувач бачить, чи влучили.
    Повертає (стан, джерело сітки): 'tapped' | 'already' | 'adb_error'; 'calibrated' | 'default'."""
    ok, _ = _sh(serial, ["input", "keyevent", "KEYCODE_WAKEUP"])
    if not ok:
        return "adb_error", ""
    source = "calibrated" if load_grid(ip) else "default"
    time.sleep(0.5)
    if is_locked(serial) is False:
        return "already", source
    _, wm = _sh(serial, ["wm", "size"])
    w, h = parse_screen_size(wm)
    _sh(serial, ["input", "swipe", str(w // 2), str(int(h * 0.85)), str(w // 2), str(int(h * 0.30)), "250"])
    time.sleep(0.8)
    x, y = pattern_points("5", find_pattern_bounds(serial, w, h, ip))[0]
    _sh(serial, [f"input motionevent DOWN {x} {y};input motionevent MOVE {x + 2} {y + 2};"
                 f"input motionevent UP {x + 2} {y + 2}"])
    return "tapped", source


def unlock(serial, pin, kind="pin", ip=""):
    """Розбудити й розблокувати: 'pin' / 'password' (текст + Enter), 'pattern' (ключ),
    'swipe' (без захисту — лише провести вгору).

    Повертає 'already' | 'unlocked' | 'still_locked' | 'unknown' | 'adb_error'."""
    ok, _ = _sh(serial, ["input", "keyevent", "KEYCODE_WAKEUP"])
    if not ok:
        return "adb_error"
    time.sleep(0.5)
    if is_locked(serial) is False:
        return "already"
    _, wm = _sh(serial, ["wm", "size"])
    w, h = parse_screen_size(wm)
    x = w // 2
    _sh(serial, ["input", "swipe", str(x), str(int(h * 0.85)), str(x), str(int(h * 0.30)), "250"])
    time.sleep(0.7)
    if kind == "pattern":
        pts = pattern_points(pin, find_pattern_bounds(serial, w, h, ip))
        _sh(serial, [pattern_script(pts)], timeout=30)
    elif kind == "swipe":
        pass
    else:
        for chunk in input_text_chunks(pin):
            _sh(serial, ["input", "text", chunk])
        time.sleep(0.2)
        _sh(serial, ["input", "keyevent", "KEYCODE_ENTER"])
    time.sleep(1.2)
    state = is_locked(serial)
    if state is None:
        return "unknown"
    return "still_locked" if state else "unlocked"
