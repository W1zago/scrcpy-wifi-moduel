"""Власні relay-сервери для програми-тунелю (сторона ПК).

Коли телефон не може дістатись до ПК напряму (CGNAT, порт не відкривається),
обидва підключаються до relay, який користувач запустив сам на своєму сервері
(tools/relay_server.py). Публічного relay у проєкту немає і не буде.

ПК тримає по одному "listen"-з'єднанню на кожен relay зі списку і на кожен
"incoming" відкриває "accept"-з'єднання, яке просто перекачує байти до
локального TunnelServer. Тобто для TunnelServer relay — звичайний клієнт:
той самий TLS, той самий HMAC телефону, relay нічого не розшифровує.

Список зберігається в build/tunnel/relays.json і потрапляє в посилання
спарювання (параметр r), тож телефон отримує його сам. На телефоні сервери
можна також додати вручну.
"""
import asyncio
import hashlib
import json
import os
import re
import socket
import threading
import time

from .common import log
from .tunnel import TUNNEL_DIR, pipe_streams

RELAY_VERSION = 1
DEFAULT_RELAY_PORT = 29556
CONNECT_TIMEOUT = 8.0
REPLY_TIMEOUT = 10.0
LISTEN_IDLE_TIMEOUT = 90.0   # relay пінгує кожні 20 с
PING_INTERVAL = 30.0
MAX_LINE = 1024
KEY_RE = re.compile(r"^[A-Za-z0-9._~-]{0,128}$")


def room_for(fingerprint):
    """Кімната на relay — з відбитку сертифіката ПК (телефон його знає зі спарювання)."""
    return hashlib.sha256(f"scrcpy-wifi-relay/{RELAY_VERSION}|{fingerprint.lower()}".encode()).hexdigest()[:32]


# ---------------- адреса relay: "ключ@хост:порт" ----------------

def parse_address(text, key=""):
    """'host', 'host:port', '[v6]:port', 'key@host:port' -> {'host','port','key'}."""
    s = (text or "").strip()
    for prefix in ("tcp://", "relay://"):
        if s.lower().startswith(prefix):
            s = s[len(prefix):]
    s = s.rstrip("/")
    if "@" in s:
        k, s = s.rsplit("@", 1)
        key = key or k
    port = DEFAULT_RELAY_PORT
    if s.startswith("["):
        end = s.find("]")
        if end < 0:
            raise ValueError("bad IPv6 address")
        host, rest = s[1:end], s[end + 1:]
        if rest:
            if not rest.startswith(":"):
                raise ValueError("bad address")
            port = rest[1:]
    elif s.count(":") == 1:
        host, port = s.split(":")
    else:
        host = s  # ім'я, IPv4 або IPv6 без порту
    host = host.strip()
    try:
        port = int(port)
    except (TypeError, ValueError):
        raise ValueError("bad port") from None
    if not host or any(c in host for c in " /,@?#"):
        raise ValueError("bad host")
    if not 1 <= port <= 65535:
        raise ValueError("bad port")
    key = (key or "").strip()
    if not KEY_RE.match(key):
        raise ValueError("the key may contain only letters, digits and . _ ~ -")
    return {"host": host, "port": port, "key": key}


def format_address(r, with_key=True):
    host = r["host"]
    hp = f"[{host}]:{r['port']}" if ":" in host else f"{host}:{r['port']}"
    return f"{r['key']}@{hp}" if with_key and r.get("key") else hp


def encode_list(relays):
    """Для посилання спарювання: 'key@host:port,host:port'."""
    return ",".join(format_address(r) for r in relays)


def decode_list(text):
    out = []
    for part in (text or "").split(","):
        if part.strip():
            try:
                out.append(parse_address(part))
            except ValueError:
                pass
    return out


# ---------------- список на диску ----------------

class RelayStore:
    def __init__(self, directory=None):
        self.path = (directory or TUNNEL_DIR) / "relays.json"
        self._lock = threading.Lock()

    def list(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return []
        out = []
        for r in data.get("relays", []):
            try:
                item = parse_address(f"{r['host']}:{r['port']}" if ":" not in str(r.get("host", ""))
                                     else f"[{r['host']}]:{r['port']}", r.get("key", ""))
            except (KeyError, ValueError):
                continue
            item["name"] = str(r.get("name", ""))[:60]
            out.append(item)
        return out

    def _write(self, items):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"relays": items}, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    def add(self, address, key="", name=""):
        r = parse_address(address, key)
        r["name"] = (name or "").strip()[:60]
        with self._lock:
            items = [x for x in self.list() if (x["host"].lower(), x["port"]) != (r["host"].lower(), r["port"])]
            items.append(r)
            self._write(items)
        return r

    def remove(self, address):
        try:
            r = parse_address(address)
        except ValueError:
            return False
        with self._lock:
            items = self.list()
            kept = [x for x in items if (x["host"].lower(), x["port"]) != (r["host"].lower(), r["port"])]
            self._write(kept)
            return len(kept) != len(items)


# ---------------- протокол ----------------

def _encode(msg):
    return (json.dumps(msg, separators=(",", ":")) + "\n").encode()


async def _read(reader, timeout):
    line = await asyncio.wait_for(reader.readline(), timeout)
    if not line:
        raise ConnectionError("relay closed the connection")
    if len(line) > MAX_LINE or not line.endswith(b"\n"):
        raise ValueError("bad reply from relay")
    msg = json.loads(line)
    if not isinstance(msg, dict):
        raise ValueError("bad reply from relay")
    return msg


async def _request(relay, msg):
    """Відкрити з'єднання з relay і надіслати перший рядок. -> (reader, writer) після 'ok'."""
    r, w = await asyncio.wait_for(asyncio.open_connection(relay["host"], relay["port"]), CONNECT_TIMEOUT)
    try:
        sock = w.get_extra_info("socket")
        if sock is not None:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        w.write(_encode(dict(msg, v=RELAY_VERSION, key=relay.get("key", ""))))
        await w.drain()
        reply = await _read(r, REPLY_TIMEOUT)
        if reply.get("t") != "ok":
            raise ConnectionError(str(reply.get("msg") or "relay refused"))
        return r, w
    except BaseException:
        w.close()
        raise


def probe(relay, timeout=CONNECT_TIMEOUT + REPLY_TIMEOUT):
    """Перевірити адресу і пароль relay. -> (True, '') або (False, причина)."""
    async def go():
        _, w = await _request(relay, {"t": "probe"})
        w.close()

    try:
        asyncio.run(asyncio.wait_for(go(), timeout))
        return True, ""
    except asyncio.TimeoutError:
        return False, "no answer (wrong address, or the port is closed on the server)"
    except (ConnectionError, OSError, ValueError) as e:
        return False, str(e) or e.__class__.__name__


# ---------------- агент: ПК чекає телефони на relay ----------------

class RelayAgent:
    """Тримає listen-з'єднання з кожним relay і переводить дзвінки на локальний TunnelServer."""

    def __init__(self, relays, fingerprint, local_port, local_host="127.0.0.1", on_event=None):
        self.relays = list(relays)
        self.room = room_for(fingerprint)
        self.local_host = local_host
        self.local_port = int(local_port)
        self.on_event = on_event or (lambda kind, info: None)
        self.status = {format_address(r, False): {"state": "connecting", "msg": ""} for r in self.relays}
        self._loop = None
        self._thread = None
        self._stop = None
        self._calls = set()  # живі задачі дзвінків (asyncio тримає на них лише слабкі посилання)

    def start(self):
        if not self.relays:
            return self
        ready = threading.Event()

        def run():
            self._loop = asyncio.new_event_loop()
            self._stop = asyncio.Event()
            ready.set()
            try:
                self._loop.run_until_complete(self._main())
            finally:
                self._loop.close()

        self._thread = threading.Thread(target=run, name="relay-agent", daemon=True)
        self._thread.start()
        ready.wait(5)
        return self

    def stop(self):
        if self._loop and self._stop:
            self._loop.call_soon_threadsafe(self._stop.set)
        if self._thread:
            self._thread.join(timeout=5)

    async def _main(self):
        loop = asyncio.get_running_loop()
        loop.set_exception_handler(lambda l, c: None if isinstance(c.get("exception"), OSError)
                                   else l.default_exception_handler(c))
        tasks = [asyncio.create_task(self._keep(r)) for r in self.relays]
        try:
            await self._stop.wait()
        finally:
            for t in tasks:
                t.cancel()
            current = asyncio.current_task()
            rest = [t for t in asyncio.all_tasks() if t is not current]
            for t in rest:
                t.cancel()
            await asyncio.gather(*rest, return_exceptions=True)

    def _set(self, relay, state, msg=""):
        name = format_address(relay, False)
        prev = self.status.get(name, {})
        self.status[name] = {"state": state, "msg": msg}
        if prev.get("state") != state or prev.get("msg") != msg:
            self.on_event("relay_" + state, {"relay": name, "msg": msg})

    async def _keep(self, relay):
        backoff = 2.0
        while True:
            started = time.monotonic()
            try:
                r, w = await _request(relay, {"t": "listen", "room": self.room})
            except (asyncio.TimeoutError, ConnectionError, OSError, ValueError) as e:
                msg = "no answer" if isinstance(e, asyncio.TimeoutError) else (str(e) or e.__class__.__name__)
                self._set(relay, "error", msg)
            else:
                self._set(relay, "connected")
                try:
                    await self._listen(relay, r, w)
                except (asyncio.TimeoutError, ConnectionError, OSError, ValueError):
                    pass
                finally:
                    w.close()
                self._set(relay, "error", "connection lost")
            if time.monotonic() - started > 60:
                backoff = 2.0
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 60.0)

    async def _listen(self, relay, reader, writer):
        async def pinger():
            try:
                while True:
                    await asyncio.sleep(PING_INTERVAL)
                    writer.write(_encode({"t": "ping"}))
                    await writer.drain()
            except (ConnectionError, OSError):
                writer.close()

        task = asyncio.create_task(pinger())
        try:
            while True:
                msg = await _read(reader, LISTEN_IDLE_TIMEOUT)
                if msg.get("t") == "incoming":
                    call = asyncio.create_task(self._answer(relay, msg.get("sid")))
                    self._calls.add(call)
                    call.add_done_callback(self._calls.discard)
        finally:
            task.cancel()

    async def _answer(self, relay, sid):
        try:
            r1, w1 = await _request(relay, {"t": "accept", "room": self.room, "sid": sid})
        except (asyncio.TimeoutError, ConnectionError, OSError, ValueError):
            return
        try:
            r2, w2 = await asyncio.wait_for(
                asyncio.open_connection(self.local_host, self.local_port), CONNECT_TIMEOUT)
        except (asyncio.TimeoutError, OSError):
            w1.close()
            return
        await pipe_streams(r1, w1, r2, w2)


def log_event(kind, info):
    if kind == "relay_connected":
        log(f"Relay {info['relay']}: connected, phones can reach this PC through it.")
    elif kind == "relay_error":
        log(f"Relay {info['relay']}: not available ({info.get('msg')}). Retrying in the background.")


def relay_cli(argv):
    """--relay [list] | add HOST[:PORT] [KEY] | remove HOST[:PORT]"""
    store = RelayStore()
    action = (argv[0].lower() if argv else "list")
    if action == "add" and len(argv) >= 2:
        try:
            r = store.add(argv[1], argv[2] if len(argv) > 2 else "")
        except ValueError as e:
            log(f"ERROR: {e}. Example: --relay add my-vps.example.com:{DEFAULT_RELAY_PORT} MyPassword")
            return 2
        log(f"Added relay {format_address(r, False)}. Checking it...")
        ok, msg = probe(r)
        log("  works." if ok else f"  not reachable right now: {msg}.")
        log("Pair the phone again (START.bat remote-pair --tunnel-app) so it gets the new list, "
            "or add the same server in the phone app.")
        return 0
    if action in ("remove", "rm", "delete") and len(argv) >= 2:
        if store.remove(argv[1]):
            log(f"Removed relay {argv[1]}.")
            return 0
        log(f"No relay {argv[1]} in the list.")
        return 1
    if action != "list":
        log("Usage: --relay | --relay add HOST[:PORT] [KEY] | --relay remove HOST[:PORT]")
        return 2
    relays = store.list()
    if not relays:
        log("No relay servers. Run tools/relay_server.py on your own server, then: "
            f"--relay add HOST:{DEFAULT_RELAY_PORT} KEY")
        return 0
    for r in relays:
        ok, msg = probe(r)
        log(f"  {format_address(r, False)}{' (key set)' if r['key'] else ''}: "
            + ("works" if ok else f"not reachable: {msg}"))
    return 0
