"""Зворотний тунель ADB: телефон сам підключається до ПК через інтернет.

Навіщо: коли телефон і ПК у різних мережах (телефон на мобільному інтернеті),
ПК не може підключитись до телефону — той за NAT/CGNAT оператора. Тому з'єднання
відкриває ТЕЛЕФОН (програма "scrcpy-wifi tunnel"), а лаунчер на ПК приймає його
і віддає локально як 127.0.0.1:<порт>, куди звичайний `adb connect` і scrcpy.

Протокол v1 (TCP телефон -> ПК, поверх TLS; ПК — TLS-сервер із самопідписаним
сертифікатом, телефон перевіряє його SHA-256 відбиток зі спарювання):

  кожне з'єднання починається з автентифікації (JSON-рядки, '\\n' в кінці):
    ПК  -> тел: {"t":"challenge","v":1,"nonce":"<hex>"}
    тел -> ПК : {"t":"hello","v":1,"dev":"<id>","role":"control"|"data","id":<n>,
                 "mac":"<hex HMAC-SHA256(secret, 'scrcpy-wifi-tunnel/1|nonce|role|id')>",
                 "name":"<модель>"}
    ПК  -> тел: {"t":"ok"}  або  {"t":"err","msg":"..."} і закриття

  control (одне на телефон, живе постійно), далі JSON-рядки в обидва боки:
    ПК  -> тел: {"t":"open","id":N}      відкрий data-з'єднання N до свого adbd
    тел -> ПК : {"t":"fail","id":N,"msg":"..."}   adbd недоступний
    будь-хто : {"t":"ping","ts":T} -> {"t":"pong","ts":T}

  data (одне на кожне TCP-з'єднання adb-клієнта): після "ok" — сирі байти
  між adb на ПК і adbd телефону (127.0.0.1:5555 на самому телефоні).
"""
import asyncio
import base64
import hashlib
import hmac
import ipaddress
import json
import secrets
import socket
import ssl
import threading
import time
import urllib.parse

from . import selfcert
from .common import ROOT, log, make_private, write_private

PROTO_VERSION = 1
DEFAULT_TUNNEL_PORT = 29555
LOCAL_PORT_BASE = 15555          # 127.0.0.1:15555 = перший спарений телефон (поза 5555-5585 емуляторів)
DEFAULT_ADBD_PORT = 5555
LINK_SCHEME = "scrcpywifi"
APP_PACKAGE = "com.scrcpywifi.tunnel"

AUTH_TIMEOUT = 15.0
OPEN_TIMEOUT = 15.0
PING_INTERVAL = 15.0
CONTROL_IDLE_TIMEOUT = 60.0
MAX_LINE = 4096

TUNNEL_DIR = ROOT / "build" / "tunnel"


# ---------------- стан: сертифікат і спарені телефони ----------------

def _b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64u(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


class TunnelState:
    """build/tunnel/: cert.pem, key.pem, devices.json (секрети спарювання)."""

    def __init__(self, directory=None):
        self.dir = directory or TUNNEL_DIR
        self.cert_path = self.dir / "cert.pem"
        self.key_path = self.dir / "key.pem"
        self.devices_path = self.dir / "devices.json"
        self._lock = threading.Lock()

    def ensure_cert(self):
        """Створити сертифікат ПК при першому запуску. -> SHA-256 відбиток."""
        with self._lock:
            for name in ("key.pem", "devices.json", "relays.json"):
                make_private(self.dir / name)  # файли, створені старими версіями
            if self.cert_path.exists() and self.key_path.exists():
                return selfcert.fingerprint_of_pem(self.cert_path)
            self.dir.mkdir(parents=True, exist_ok=True)
            log("Tunnel: creating the PC certificate (once)...")
            return selfcert.write_pem_pair(self.cert_path, self.key_path,
                                           common_name=f"scrcpy-wifi {socket.gethostname()}")

    def devices(self):
        try:
            data = json.loads(self.devices_path.read_text(encoding="utf-8"))
            return [d for d in data.get("devices", []) if d.get("id") and d.get("secret")]
        except Exception:
            return []

    def get(self, dev_id):
        return next((d for d in self.devices() if d["id"] == dev_id), None)

    def _write(self, items):
        self.dir.mkdir(parents=True, exist_ok=True)
        write_private(self.devices_path,
                      json.dumps({"devices": items}, ensure_ascii=False, indent=1))

    def new_device(self, name="", hosts=None):
        """Новий запис спарювання (свій секрет і свій локальний порт)."""
        with self._lock:
            items = self.devices()
            used = {int(d.get("local_port", 0)) for d in items}
            port = LOCAL_PORT_BASE
            while port in used:
                port += 1
            dev = {
                "id": secrets.token_hex(8),
                "secret": _b64u(secrets.token_bytes(32)),
                "name": (name or "").strip(),
                "local_port": port,
                "hosts": list(hosts or []),
                "created": int(time.time()),
            }
            items.append(dev)
            self._write(items)
            return dev

    def update(self, dev_id, **fields):
        with self._lock:
            items = self.devices()
            for d in items:
                if d["id"] == dev_id:
                    d.update(fields)
            self._write(items)

    def forget(self, dev_id):
        with self._lock:
            items = self.devices()
            kept = [d for d in items if d["id"] != dev_id]
            self._write(kept)
            return len(kept) != len(items)


# ---------------- протокол ----------------

def compute_mac(secret_b64, nonce, role, conn_id=0):
    msg = f"scrcpy-wifi-tunnel/{PROTO_VERSION}|{nonce}|{role}|{int(conn_id)}".encode()
    return hmac.new(_unb64u(secret_b64), msg, hashlib.sha256).hexdigest()


def verify_hello(dev, nonce, hello):
    if not dev or not isinstance(hello, dict) or hello.get("t") != "hello":
        return False
    role = hello.get("role")
    if role not in ("control", "data"):
        return False
    try:
        conn_id = int(hello.get("id", 0) or 0)
    except (TypeError, ValueError):
        return False
    mac = hello.get("mac")
    # compare_digest кидає TypeError на не-ASCII рядку — сміття з інтернету просто відмова
    if not isinstance(mac, str) or not mac.isascii():
        return False
    expected = compute_mac(dev["secret"], nonce, role, conn_id)
    return hmac.compare_digest(expected, mac)


def pairing_link(dev, hosts, port, fingerprint, pc_name="", adbd_port=DEFAULT_ADBD_PORT, relays=""):
    """Посилання спарювання: scrcpywifi://pair?... (програма на телефоні його відкриває).

    relays — власні relay-сервери, рядок 'key@host:port,...' (relay.encode_list)."""
    q = {
        "v": PROTO_VERSION,
        "h": ",".join(hosts),
        "p": int(port),
        "fp": fingerprint,
        "d": dev["id"],
        "k": dev["secret"],
        "n": pc_name or socket.gethostname(),
        "a": int(adbd_port),
    }
    if relays:
        q["r"] = relays
    return f"{LINK_SCHEME}://pair?{urllib.parse.urlencode(q)}"


def parse_pairing_link(link):
    u = urllib.parse.urlparse(link.strip())
    if u.scheme != LINK_SCHEME or u.netloc != "pair":
        raise ValueError("not a scrcpywifi://pair link")
    q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
    return {
        "hosts": [h for h in q.get("h", "").split(",") if h],
        "port": int(q["p"]),
        "fingerprint": q["fp"].lower(),
        "dev": q["d"],
        "secret": q["k"],
        "pc_name": q.get("n", ""),
        "adbd_port": int(q.get("a", DEFAULT_ADBD_PORT)),
        "relays": q.get("r", ""),
    }


def encode_msg(msg):
    return (json.dumps(msg, separators=(",", ":")) + "\n").encode()


async def read_msg(reader, timeout=None):
    line = await asyncio.wait_for(reader.readline(), timeout) if timeout else await reader.readline()
    if not line:
        raise ConnectionError("connection closed")
    if len(line) > MAX_LINE or not line.endswith(b"\n"):
        raise ValueError("bad protocol line")
    msg = json.loads(line)
    if not isinstance(msg, dict):
        raise ValueError("bad protocol message")
    return msg


# ---------------- адреси ПК для спарювання ----------------

def global_ipv6_addresses(limit=3):
    """Глобальні IPv6 цього ПК (до них телефон може дістатись без NAT, якщо пускає фаєрвол)."""
    found = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET6):
            ip = info[4][0].split("%")[0]
            try:
                if ipaddress.ip_address(ip).is_global and ip not in found:
                    found.append(ip)
            except ValueError:
                pass
    except OSError:
        pass
    return found[:limit]


def lan_ipv4_address():
    """Основна LAN-адреса ПК (джерело маршруту за замовчуванням) або ''."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("192.0.2.1", 9))  # UDP connect лише обирає маршрут, пакети не йдуть
            ip = s.getsockname()[0]
        finally:
            s.close()
    except OSError:
        return ""
    return "" if ip.startswith("127.") or ip == "0.0.0.0" else ip


# ---------------- сервер ----------------

class TunnelOpenError(Exception):
    pass


class _Control:
    def __init__(self, dev, name, peer, writer):
        self.dev = dev
        self.name = name
        self.peer = peer
        self.writer = writer
        self.rtt_ms = None
        self.connected_at = time.time()
        self._lock = asyncio.Lock()

    async def send(self, msg):
        async with self._lock:
            self.writer.write(encode_msg(msg))
            await self.writer.drain()

    def close(self):
        self.writer.close()


async def _pump(src, dst, stats, key):
    try:
        while True:
            data = await src.read(65536)
            if not data:
                break
            dst.write(data)
            stats[key] = stats.get(key, 0) + len(data)
            await dst.drain()
    except (ConnectionError, OSError, ssl.SSLError, asyncio.IncompleteReadError):
        pass


async def pipe_streams(r1, w1, r2, w2, stats=None):
    """Перекачувати байти в обидва боки, поки одна сторона не закриється."""
    stats = stats if stats is not None else {}
    tasks = [asyncio.create_task(_pump(r1, w2, stats, "up")),
             asyncio.create_task(_pump(r2, w1, stats, "down"))]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tasks:
            t.cancel()
        for w in (w1, w2):
            try:
                w.close()
            except Exception:
                pass


class TunnelServer:
    """TLS-сервер для телефонів + локальні порти 127.0.0.1:<local_port> для adb.

    Працює у власному потоці з asyncio-циклом. on_event(kind, info) викликається
    з цього потоку: 'phone_connected', 'phone_disconnected', 'open_failed'.
    """

    def __init__(self, state, port=DEFAULT_TUNNEL_PORT, on_event=None, bind_host=None,
                 local_host="127.0.0.1"):
        self.state = state
        self.port = int(port)
        self.bind_host = bind_host
        self.local_host = local_host
        self.on_event = on_event or (lambda kind, info: None)
        self._loop = None
        self._thread = None
        self._ready = threading.Event()
        self._start_error = None
        self._stop = None
        self._controls = {}       # dev_id -> _Control
        self._pending = {}        # (dev_id, conn_id) -> Future
        self._local_servers = {}  # dev_id -> asyncio.Server
        self._next_id = 0
        self._phone_event = threading.Event()
        self.stats = {}           # dev_id -> {"up": bytes, "down": bytes}
        self.last_fail = {}       # dev_id -> останнє повідомлення телефону про помилку
        self.bound_port = None

    # ---- керування з основного потоку ----

    def start(self, timeout=10.0):
        self._thread = threading.Thread(target=self._run, name="tunnel-server", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout):
            raise RuntimeError("tunnel server did not start")
        if self._start_error:
            raise self._start_error
        return self

    def stop(self):
        if self._loop and self._stop:
            self._loop.call_soon_threadsafe(self._stop.set)
        if self._thread:
            self._thread.join(timeout=5)

    def connected(self):
        """Підключені телефони: [{'id','name','peer','rtt_ms','local_port'}]."""
        out = []
        for dev_id, c in list(self._controls.items()):
            out.append({"id": dev_id, "name": c.name, "peer": c.peer, "rtt_ms": c.rtt_ms,
                        "local_port": int(c.dev.get("local_port", 0))})
        return out

    def wait_for_phone(self, timeout=None, dev_id=None):
        """Чекати поки підключиться телефон (dev_id — саме цей). -> інфо (як у connected()) або None."""
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            phones = [p for p in self.connected() if dev_id in (None, p["id"])]
            if phones:
                return phones[0]
            left = None if deadline is None else deadline - time.monotonic()
            if left is not None and left <= 0:
                return None
            self._phone_event.clear()
            # коротке очікування: подія могла прийти між connected() і clear()
            self._phone_event.wait(0.5 if left is None else min(0.5, left))

    def rtt_ms(self, dev_id):
        c = self._controls.get(dev_id)
        return c.rtt_ms if c else None

    # ---- цикл ----

    def _run(self):
        self._loop = asyncio.new_event_loop()
        try:
            self._loop.run_until_complete(self._main())
        except Exception as e:  # помилка старту вже передана в start()
            if not self._ready.is_set():
                self._start_error = e
                self._ready.set()
        finally:
            self._loop.close()

    @staticmethod
    def _loop_exception(loop, context):
        # Обрив з'єднання телефоном (мобільний інтернет) — норма, не друкуємо трасу.
        # На Windows asyncio інакше пише 'ConnectionResetError ... _call_connection_lost'.
        if isinstance(context.get("exception"), (ConnectionError, ssl.SSLError, OSError)):
            return
        loop.default_exception_handler(context)

    async def _main(self):
        asyncio.get_running_loop().set_exception_handler(self._loop_exception)
        self._stop = asyncio.Event()
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(str(self.state.cert_path), str(self.state.key_path))
        try:
            server = await asyncio.start_server(self._on_remote, host=self.bind_host, port=self.port,
                                                ssl=ctx, ssl_handshake_timeout=AUTH_TIMEOUT)
        except OSError as e:
            self._start_error = OSError(f"cannot listen on port {self.port}: {e}")
            self._ready.set()
            return
        self.bound_port = server.sockets[0].getsockname()[1]
        for dev in self.state.devices():
            await self._add_local_listener(dev)
        self._ready.set()
        try:
            await self._stop.wait()
        finally:
            server.close()
            for s in self._local_servers.values():
                s.close()
            for c in list(self._controls.values()):
                c.close()
            current = asyncio.current_task()
            rest = [t for t in asyncio.all_tasks() if t is not current]
            for t in rest:
                t.cancel()
            await asyncio.gather(*rest, return_exceptions=True)

    async def _add_local_listener(self, dev):
        if dev["id"] in self._local_servers:
            return
        port = int(dev.get("local_port", 0))
        try:
            srv = await asyncio.start_server(
                lambda r, w, d=dev["id"]: self._on_local(d, r, w), self.local_host, port)
        except OSError as e:
            log(f"Tunnel: local port {self.local_host}:{port} is busy ({e}) - "
                f"phone '{dev.get('name') or dev['id']}' will not be reachable.")
            return
        self._local_servers[dev["id"]] = srv

    async def _on_remote(self, reader, writer):
        peer = writer.get_extra_info("peername")
        peer_s = f"{peer[0]}:{peer[1]}" if peer else "?"
        try:
            nonce = secrets.token_hex(16)
            writer.write(encode_msg({"t": "challenge", "v": PROTO_VERSION, "nonce": nonce}))
            await writer.drain()
            hello = await read_msg(reader, AUTH_TIMEOUT)
            # з диска: телефон могли спарити, поки сервер уже працював
            dev = self.state.get(str(hello.get("dev", "")))
            if not verify_hello(dev, nonce, hello):
                log(f"Tunnel: rejected connection from {peer_s} (unknown phone or bad key).")
                writer.write(encode_msg({"t": "err", "msg": "auth failed"}))
                await writer.drain()
                return
            writer.write(encode_msg({"t": "ok"}))
            await writer.drain()
            if hello["role"] == "control":
                await self._run_control(dev, str(hello.get("name", ""))[:80], peer_s, reader, writer)
            else:
                await self._run_data(dev, int(hello.get("id", 0) or 0), reader, writer)
        except (asyncio.TimeoutError, ConnectionError, ssl.SSLError, ValueError, OSError):
            pass
        finally:
            writer.close()

    async def _run_control(self, dev, name, peer, reader, writer):
        dev_id = dev["id"]
        await self._add_local_listener(dev)
        old = self._controls.get(dev_id)
        if old:
            old.close()  # телефон перепідключився — старе з'єднання вже мертве
        ctl = _Control(dev, name or dev.get("name", ""), peer, writer)
        self._controls[dev_id] = ctl
        self.stats.setdefault(dev_id, {})
        self._phone_event.set()
        self.on_event("phone_connected", {"id": dev_id, "name": ctl.name, "peer": peer,
                                          "local_port": int(dev.get("local_port", 0))})
        pinger = asyncio.create_task(self._pinger(ctl))
        try:
            while True:
                msg = await read_msg(reader, CONTROL_IDLE_TIMEOUT)
                t = msg.get("t")
                if t == "ping":
                    await ctl.send({"t": "pong", "ts": msg.get("ts")})
                elif t == "pong":
                    ts = msg.get("ts")
                    if isinstance(ts, (int, float)):
                        ctl.rtt_ms = max(0, int(time.monotonic() * 1000 - ts))
                elif t == "fail":
                    reason = str(msg.get("msg", "phone could not reach adbd"))[:200]
                    self.last_fail[dev_id] = reason
                    fut = self._pending.get((dev_id, msg.get("id")))
                    if fut and not fut.done():
                        fut.set_exception(TunnelOpenError(reason))
        finally:
            pinger.cancel()
            if self._controls.get(dev_id) is ctl:
                del self._controls[dev_id]
                if not self._controls:
                    self._phone_event.clear()
                self.on_event("phone_disconnected", {"id": dev_id, "name": ctl.name})

    async def _pinger(self, ctl):
        try:
            while True:
                await ctl.send({"t": "ping", "ts": int(time.monotonic() * 1000)})
                await asyncio.sleep(PING_INTERVAL)
        except (ConnectionError, OSError, ssl.SSLError):
            ctl.close()

    async def _run_data(self, dev, conn_id, reader, writer):
        fut = self._pending.get((dev["id"], conn_id))
        if fut is None or fut.done():
            return  # ніхто не чекає (adb-клієнт вже пішов)
        done = asyncio.Event()
        fut.set_result((reader, writer, done))
        await done.wait()

    async def _on_local(self, dev_id, reader, writer):
        try:
            ctl = self._controls.get(dev_id)
            if ctl is None:
                return  # телефон не підключений — adb побачить відмову одразу
            self._next_id += 1
            conn_id = self._next_id
            fut = asyncio.get_running_loop().create_future()
            self._pending[(dev_id, conn_id)] = fut
            try:
                await ctl.send({"t": "open", "id": conn_id})
                r2, w2, done = await asyncio.wait_for(fut, OPEN_TIMEOUT)
            except TunnelOpenError as e:
                self.on_event("open_failed", {"id": dev_id, "msg": str(e)})
                return
            except (asyncio.TimeoutError, ConnectionError, OSError, ssl.SSLError):
                self.on_event("open_failed", {"id": dev_id, "msg": "phone did not open the data connection"})
                return
            finally:
                self._pending.pop((dev_id, conn_id), None)
            try:
                await pipe_streams(reader, writer, r2, w2, self.stats.setdefault(dev_id, {}))
            finally:
                done.set()
        finally:
            writer.close()
