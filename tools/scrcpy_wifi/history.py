"""Історія підключених пристроїв (недавні телефони для підключення в один клік).

Зберігається в build/devices.json (build/ не комітиться). Ключ — IP: порт
Бездротового налагодження змінюється після перезавантаження телефону, тому
пам'ятаємо останній робочий порт, а при підключенні він за потреби підбирається
заново. Старий build/last_phone.txt підхоплюється один раз (міграція).
"""
import json
import os
import threading
import time

from .common import ROOT, _split_serial

STATE_DIR = ROOT / "build"
HISTORY_FILE = STATE_DIR / "devices.json"
LEGACY_FILE = STATE_DIR / "last_phone.txt"
MAX_ENTRIES = 10

_lock = threading.Lock()


def _read():
    try:
        data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
        items = data.get("devices", []) if isinstance(data, dict) else []
        return [d for d in items if isinstance(d, dict) and d.get("ip")]
    except Exception:
        pass
    # Міграція зі старого формату (один рядок IP:port)
    try:
        serial = LEGACY_FILE.read_text(encoding="utf-8").strip().splitlines()[0].strip()
        if serial:
            ip, port = _split_serial(serial, 5555)
            return [{"ip": ip, "port": port, "name": "", "last_connected": 0, "count": 1}]
    except Exception:
        pass
    return []


def _write(items):
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = HISTORY_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps({"devices": items}, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        os.replace(tmp, HISTORY_FILE)  # атомарно: файл ніколи не буде напівзаписаним
    except Exception:
        pass


def record_connection(ip, port, name=""):
    """Запам'ятати успішне підключення (піднімає пристрій нагору списку)."""
    ip = (ip or "").strip()
    if not ip:
        return
    try:
        port = int(port)
    except Exception:
        return
    with _lock:
        items = _read()
        old = next((d for d in items if d["ip"] == ip), None)
        items = [d for d in items if d["ip"] != ip]
        entry = {
            "ip": ip,
            "port": port,
            "name": (name or "").strip() or (old or {}).get("name", ""),
            "last_connected": int(time.time()),
            "count": int((old or {}).get("count", 0)) + 1,
        }
        items.insert(0, entry)
        _write(items[:MAX_ENTRIES])


def list_recent(limit=MAX_ENTRIES):
    """Недавні пристрої, найсвіжіший першим."""
    with _lock:
        items = _read()
    items.sort(key=lambda d: d.get("last_connected", 0), reverse=True)
    return items[:limit]


def forget(ip):
    """Прибрати пристрій з історії. True якщо щось видалили."""
    with _lock:
        items = _read()
        kept = [d for d in items if d.get("ip") != ip]
        if len(kept) == len(items):
            return False
        _write(kept)
        return True


def known_ports(ip):
    """Порти, на яких цей IP колись підключався (кандидати для прощупу)."""
    return [int(d["port"]) for d in list_recent() if d.get("ip") == ip and d.get("port")]


# ---- сумісність зі старим API (один «останній» пристрій) ----

def save_last_phone(serial):
    """Запам'ятати останній робочий пристрій ('IP:port')."""
    ip, port = _split_serial((serial or "").strip(), 0)
    if ip and port:
        record_connection(ip, port)


def load_last_phone():
    """'IP:port' останнього пристрою або ''."""
    recent = list_recent(1)
    if recent:
        return f"{recent[0]['ip']}:{recent[0]['port']}"
    return ""
