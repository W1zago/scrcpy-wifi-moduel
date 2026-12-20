#!/usr/bin/env python3
"""scrcpy-wifi relay: власний сервер-посередник для віддаленого режиму.

Навіщо: телефон (програма-тунель) підключається до ПК напряму, але якщо ПК за
"сірим" IP (CGNAT) або порт на роутері не відкрити, напряму не вийде. Тоді і ПК,
і телефон самі підключаються до цього relay, а він лише з'єднує їх між собою.

Relay НЕ бачить екран і ключі: всередині йде той самий TLS між телефоном і ПК
(телефон перевіряє відбиток сертифіката ПК), relay просто перекладає байти.
Ніякого публічного сервера в проєкті немає: кожен запускає свій, на своєму VPS.

Запуск (Python 3.8+, без залежностей, файл можна просто скопіювати на сервер):

    python3 relay_server.py --port 29556 --key <пароль>

Потім адресу <IP або домен VPS>:29556 і цей пароль додати в програмі на ПК
і на телефоні (список "Власні сервери"). Без --key будь-хто, хто знає адресу,
зможе користуватись вашим relay (але не вашим телефоном).

Протокол v1 (звичайний TCP, перший рядок — JSON з '\\n' в кінці):

  клієнт -> relay: {"t":"listen"|"dial"|"accept"|"probe","v":1,"room":"<hex>","key":"...","sid":N}
  relay -> клієнт: {"t":"ok"}  або  {"t":"err","msg":"..."} і закриття

  listen  — ПК чекає телефони в кімнаті room (одне з'єднання на ПК, живе постійно);
            relay шле йому {"t":"incoming","sid":N} на кожен телефон і {"t":"ping"} раз на 20 с.
  dial    — телефон хоче до ПК з кімнати room; "ok" приходить, коли ПК прийняв.
  accept  — ПК відповідає на incoming sid=N новим з'єднанням.
  probe   — перевірка адреси і пароля (програми показують "сервер працює").
  Після "ok" на dial/accept — сирі байти між телефоном і ПК (там TLS тунелю).
"""
import argparse
import asyncio
import hmac
import itertools
import json
import logging
import re

VERSION = 1
DEFAULT_PORT = 29556
MAX_LINE = 1024
HELLO_TIMEOUT = 10.0
ACCEPT_TIMEOUT = 15.0
PING_INTERVAL = 20.0
ROOM_RE = re.compile(r"^[0-9a-f]{16,64}$")

log = logging.getLogger("relay")


def encode(msg):
    return (json.dumps(msg, separators=(",", ":")) + "\n").encode()


async def read_line(reader, timeout):
    line = await asyncio.wait_for(reader.readline(), timeout)
    if not line:
        raise ConnectionError("closed")
    if len(line) > MAX_LINE or not line.endswith(b"\n"):
        raise ValueError("bad line")
    msg = json.loads(line)
    if not isinstance(msg, dict):
        raise ValueError("bad message")
    return msg


async def _pump(src, dst):
    try:
        while True:
            data = await src.read(65536)
            if not data:
                break
            dst.write(data)
            await dst.drain()
    except (ConnectionError, OSError, asyncio.IncompleteReadError):
        pass


async def splice(r1, w1, r2, w2):
    tasks = [asyncio.ensure_future(_pump(r1, w2)), asyncio.ensure_future(_pump(r2, w1))]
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


class _Listener:
    def __init__(self, writer):
        self.writer = writer
        self.lock = asyncio.Lock()

    async def send(self, msg):
        async with self.lock:
            self.writer.write(encode(msg))
            await self.writer.drain()


class Relay:
    def __init__(self, key="", max_conns=256, max_per_ip=32):
        self.key = key or ""
        self.max_conns = max_conns
        self.max_per_ip = max_per_ip
        self.listeners = {}      # room -> _Listener
        self.pending = {}        # (room, sid) -> Future[(reader, writer)]
        self.sids = itertools.count(1)
        self.conns = 0
        self.per_ip = {}
        self.server = None

    async def start(self, host, port):
        self.server = await asyncio.start_server(self.handle, host or None, port)
        return self.server

    def bound_port(self):
        return self.server.sockets[0].getsockname()[1]

    def close(self):
        if self.server:
            self.server.close()
        for lst in list(self.listeners.values()):
            lst.writer.close()

    def _key_ok(self, given):
        if not self.key:
            return True
        if not isinstance(given, str) or not given.isascii():
            return False
        return hmac.compare_digest(given.encode(), self.key.encode())

    async def handle(self, reader, writer):
        peer = writer.get_extra_info("peername")
        ip = peer[0] if peer else "?"
        if self.conns >= self.max_conns or self.per_ip.get(ip, 0) >= self.max_per_ip:
            writer.close()
            return
        self.conns += 1
        self.per_ip[ip] = self.per_ip.get(ip, 0) + 1
        handed_off = False
        try:
            try:
                hello = await read_line(reader, HELLO_TIMEOUT)
            except (asyncio.TimeoutError, ConnectionError, ValueError, OSError):
                return
            kind = hello.get("t")
            room = str(hello.get("room", ""))
            if not self._key_ok(hello.get("key", "")):
                await self._err(writer, "wrong relay key")
                return
            if kind == "probe":
                writer.write(encode({"t": "ok", "v": VERSION}))
                await writer.drain()
                return
            if not ROOM_RE.match(room):
                await self._err(writer, "bad room")
                return
            if kind == "listen":
                await self._listen(room, ip, reader, writer)
            elif kind == "dial":
                await self._dial(room, ip, reader, writer)
            elif kind == "accept":
                handed_off = self._accept(room, hello.get("sid"), reader, writer)
                if handed_off:
                    return
                await self._err(writer, "no such call")
            else:
                await self._err(writer, "unknown request")
        except (ConnectionError, OSError, ValueError):
            pass
        finally:
            self.conns -= 1
            self.per_ip[ip] -= 1
            if not self.per_ip[ip]:
                del self.per_ip[ip]
            if not handed_off:
                writer.close()

    @staticmethod
    async def _err(writer, msg):
        try:
            writer.write(encode({"t": "err", "msg": msg}))
            await writer.drain()
        except (ConnectionError, OSError):
            pass

    async def _listen(self, room, ip, reader, writer):
        old = self.listeners.get(room)
        if old:
            old.writer.close()  # той самий ПК перепідключився: старе з'єднання вже мертве
        lst = _Listener(writer)
        self.listeners[room] = lst
        await lst.send({"t": "ok", "v": VERSION})
        log.info("PC %s listening in room %s..", ip, room[:8])

        async def pinger():
            try:
                while True:
                    await asyncio.sleep(PING_INTERVAL)
                    await lst.send({"t": "ping"})
            except (ConnectionError, OSError):
                writer.close()

        task = asyncio.ensure_future(pinger())
        try:
            while True:  # ПК може слати ping; нам вони лише показують, що він живий
                await read_line(reader, PING_INTERVAL * 4)
        except (asyncio.TimeoutError, ConnectionError, ValueError, OSError):
            pass
        finally:
            task.cancel()
            if self.listeners.get(room) is lst:
                del self.listeners[room]
            log.info("PC %s left room %s..", ip, room[:8])

    async def _dial(self, room, ip, reader, writer):
        lst = self.listeners.get(room)
        if lst is None:
            await self._err(writer, "PC is not connected to this relay")
            return
        sid = next(self.sids)
        fut = asyncio.get_running_loop().create_future()
        self.pending[(room, sid)] = fut
        try:
            await lst.send({"t": "incoming", "sid": sid})
            r2, w2 = await asyncio.wait_for(fut, ACCEPT_TIMEOUT)
        except (asyncio.TimeoutError, ConnectionError, OSError):
            await self._err(writer, "PC did not answer")
            return
        finally:
            self.pending.pop((room, sid), None)
        try:
            ok = encode({"t": "ok", "v": VERSION})
            writer.write(ok)
            w2.write(ok)
            await writer.drain()
            await w2.drain()
        except (ConnectionError, OSError):
            w2.close()
            return
        await splice(reader, writer, r2, w2)

    def _accept(self, room, sid, reader, writer):
        fut = self.pending.get((room, sid))
        if fut is None or fut.done():
            return False
        fut.set_result((reader, writer))
        return True


def main(argv=None):
    ap = argparse.ArgumentParser(description="scrcpy-wifi relay: your own meeting point for the PC and the phone")
    ap.add_argument("--host", default="", help="Address to listen on (default: all)")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"TCP port (default {DEFAULT_PORT})")
    ap.add_argument("--key", default="", help="Password; the PC and the phone must use the same one")
    ap.add_argument("--max-conns", type=int, default=256)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    if not args.key:
        log.warning("No --key: anyone who knows this address can use the relay.")

    async def run():
        relay = Relay(key=args.key, max_conns=args.max_conns)
        server = await relay.start(args.host, args.port)
        log.info("scrcpy-wifi relay v%d listening on TCP %s", VERSION,
                 ", ".join(str(s.getsockname()[:2]) for s in server.sockets))
        async with server:
            await server.serve_forever()

    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
