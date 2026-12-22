"""Тести зворотного тунелю: сертифікат, протокол, сервер з фейковим телефоном, UPnP-парсери.

Без справжнього телефону: «телефон» тут — Python-клієнт протоколу v1, а його
adbd — локальний ехо-сервер. Усе на 127.0.0.1.
"""
import asyncio
import hashlib
import os
import socket
import ssl
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

from scrcpy_wifi import relay, selfcert, tailscale, tunnel, upnp  # noqa: E402


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class FakePhone:
    """Мінімальна реалізація телефонної сторони протоколу (як у програмі на Kotlin)."""

    def __init__(self, link, adbd_port, wrong_secret=False, relay=None):
        self.cfg = tunnel.parse_pairing_link(link)
        self.relay = relay  # {'host','port','key'}: йти через relay, як програма на телефоні
        self.adbd_port = adbd_port
        if wrong_secret:
            self.cfg["secret"] = tunnel._b64u(b"x" * 32)
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.auth_result = None
        self.pinned_ok = None
        self._ctl_writer = None

    def _ctx(self):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE  # перевіряємо відбиток вручну, як телефон
        return ctx

    async def _connect(self, role, conn_id=0):
        if self.relay:
            r, w = await asyncio.open_connection(self.relay["host"], self.relay["port"])
            w.write(tunnel.encode_msg({"t": "dial", "v": 1, "room": relay.room_for(self.cfg["fingerprint"]),
                                       "key": self.relay.get("key", "")}))
            await w.drain()
            resp = await tunnel.read_msg(r, 5)
            if resp.get("t") != "ok":
                w.close()
                raise ConnectionError(resp.get("msg"))
            await w.start_tls(self._ctx())
        else:
            r, w = await asyncio.open_connection("127.0.0.1", self.cfg["port"], ssl=self._ctx())
        der = w.get_extra_info("ssl_object").getpeercert(binary_form=True)
        self.pinned_ok = hashlib.sha256(der).hexdigest() == self.cfg["fingerprint"]
        if not self.pinned_ok:
            w.close()
            raise ConnectionError("fingerprint mismatch")
        ch = await tunnel.read_msg(r, 5)
        mac = tunnel.compute_mac(self.cfg["secret"], ch["nonce"], role, conn_id)
        w.write(tunnel.encode_msg({"t": "hello", "v": 1, "dev": self.cfg["dev"], "role": role,
                                   "id": conn_id, "mac": mac, "name": "FakePhone"}))
        await w.drain()
        resp = await tunnel.read_msg(r, 5)
        self.auth_result = resp.get("t")
        if resp.get("t") != "ok":
            w.close()
            raise ConnectionError("auth failed")
        return r, w

    async def _control(self):
        r, w = await self._connect("control")
        self._ctl_writer = w
        while True:
            msg = await tunnel.read_msg(r)
            if msg["t"] == "ping":
                w.write(tunnel.encode_msg({"t": "pong", "ts": msg["ts"]}))
                await w.drain()
            elif msg["t"] == "open":
                asyncio.ensure_future(self._open(msg["id"], w))

    async def _open(self, conn_id, ctl_w):
        try:
            ar, aw = await asyncio.open_connection("127.0.0.1", self.adbd_port)
        except OSError:
            ctl_w.write(tunnel.encode_msg({"t": "fail", "id": conn_id, "msg": "adbd not reachable"}))
            await ctl_w.drain()
            return
        r, w = await self._connect("data", conn_id)
        await tunnel.pipe_streams(r, w, ar, aw)

    def start(self):
        fut = asyncio.run_coroutine_threadsafe(self._control(), self.loop)
        return fut

    def stop(self):
        def _close():
            if self._ctl_writer:
                self._ctl_writer.close()
            for t in asyncio.all_tasks(self.loop):
                t.cancel()
        self.loop.call_soon_threadsafe(_close)
        time.sleep(0.1)
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=2)
        if not self.thread.is_alive():
            self.loop.close()


class EchoServer:
    """«adbd» на телефоні: повертає все, що отримав."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._echo, args=(c,), daemon=True).start()

    @staticmethod
    def _echo(c):
        with c:
            while True:
                data = c.recv(65536)
                if not data:
                    return
                c.sendall(data)

    def close(self):
        self.sock.close()


class SelfCertTest(unittest.TestCase):
    def test_der_int_sign_bit(self):
        self.assertEqual(selfcert._int(0x80), b"\x02\x02\x00\x80")
        self.assertEqual(selfcert._int(0x7F), b"\x02\x01\x7f")
        self.assertEqual(selfcert._oid("1.2.840.113549.1.1.11").hex(), "06092a864886f70d01010b")

    def test_cert_loads_and_handshakes(self):
        with tempfile.TemporaryDirectory() as d:
            cert, key = Path(d) / "c.pem", Path(d) / "k.pem"
            fp = selfcert.write_pem_pair(cert, key)
            self.assertEqual(fp, selfcert.fingerprint_of_pem(cert))
            sctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            sctx.load_cert_chain(cert, key)  # кине помилку, якщо ключ не пасує сертифікату
            ls = socket.socket()
            ls.bind(("127.0.0.1", 0))
            ls.listen(1)

            def serve():
                c, _ = ls.accept()
                with sctx.wrap_socket(c, server_side=True) as s:
                    s.sendall(b"ok")
            threading.Thread(target=serve, daemon=True).start()
            cctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            cctx.check_hostname = False
            cctx.verify_mode = ssl.CERT_NONE
            with cctx.wrap_socket(socket.create_connection(ls.getsockname())) as s:
                self.assertEqual(s.recv(2), b"ok")
                self.assertEqual(selfcert.fingerprint(s.getpeercert(True)), fp)
            ls.close()


class ProtocolTest(unittest.TestCase):
    def test_link_roundtrip(self):
        dev = {"id": "abcd", "secret": tunnel._b64u(b"s" * 32)}
        link = tunnel.pairing_link(dev, ["1.2.3.4", "2001:db8::1", "192.168.1.5"], 29555,
                                   "ff" * 32, "MY-PC", 5555)
        self.assertTrue(link.startswith("scrcpywifi://pair?"))
        cfg = tunnel.parse_pairing_link(link)
        self.assertEqual(cfg["hosts"], ["1.2.3.4", "2001:db8::1", "192.168.1.5"])
        self.assertEqual(cfg["port"], 29555)
        self.assertEqual(cfg["dev"], "abcd")
        self.assertEqual(cfg["secret"], dev["secret"])
        self.assertEqual(cfg["pc_name"], "MY-PC")
        self.assertNotIn("'", link)  # посилання передається в adb shell у '...'

    def test_mac_binds_role_and_id(self):
        dev = {"id": "x", "secret": tunnel._b64u(b"k" * 32)}
        good = {"t": "hello", "role": "data", "id": 7, "mac": tunnel.compute_mac(dev["secret"], "n1", "data", 7)}
        self.assertTrue(tunnel.verify_hello(dev, "n1", good))
        self.assertFalse(tunnel.verify_hello(dev, "n2", good))           # інший nonce
        self.assertFalse(tunnel.verify_hello(dev, "n1", dict(good, id=8)))
        self.assertFalse(tunnel.verify_hello(dev, "n1", dict(good, role="control")))
        self.assertFalse(tunnel.verify_hello(None, "n1", good))
        self.assertFalse(tunnel.verify_hello(dev, "n1", dict(good, mac="ключ")))  # не-ASCII
        self.assertFalse(tunnel.verify_hello(dev, "n1", dict(good, mac=123)))

    def test_mac_known_vector(self):
        # Той самий вектор перевіряє і програма на телефоні (TunnelProtocolTest.kt)
        secret = tunnel._b64u(bytes(range(32)))
        self.assertEqual(secret, "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8")
        self.assertEqual(tunnel.compute_mac(secret, "00112233", "data", 5),
                         "6d621981d9d1b1abbc25a678247b6d41774592ec99d6c6972dcead2ccb598440")

    def test_state_allocates_distinct_ports(self):
        with tempfile.TemporaryDirectory() as d:
            st = tunnel.TunnelState(Path(d))
            a = st.new_device("A")
            b = st.new_device("B")
            self.assertEqual(a["local_port"], tunnel.LOCAL_PORT_BASE)
            self.assertEqual(b["local_port"], tunnel.LOCAL_PORT_BASE + 1)
            self.assertNotEqual(a["secret"], b["secret"])
            self.assertTrue(st.forget(a["id"]))
            c = st.new_device("C")
            self.assertEqual(c["local_port"], tunnel.LOCAL_PORT_BASE)  # звільнений порт знову в ділі


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.state = tunnel.TunnelState(Path(cls._tmp.name))
        cls.fp = cls.state.ensure_cert()

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def setUp(self):
        self.dev = self.state.new_device("Phone")
        self.local_port = _free_port()
        self.state.update(self.dev["id"], local_port=self.local_port)
        self.events = []
        self.server = tunnel.TunnelServer(self.state, port=0, bind_host="127.0.0.1",
                                          on_event=lambda k, i: self.events.append((k, i))).start()
        self.link = tunnel.pairing_link(self.dev, ["127.0.0.1"], self.server.bound_port, self.fp)
        self.echo = EchoServer()
        self.phones = []

    def tearDown(self):
        for p in self.phones:
            p.stop()
        self.server.stop()
        self.echo.close()
        self.state.forget(self.dev["id"])

    def _phone(self, **kw):
        p = FakePhone(self.link, kw.pop("adbd_port", self.echo.port), **kw)
        self.phones.append(p)
        p.start()
        return p

    def _local(self):
        s = socket.create_connection(("127.0.0.1", self.local_port), timeout=5)
        return s

    def test_no_phone_local_connection_is_refused_fast(self):
        s = self._local()
        t0 = time.time()
        self.assertEqual(s.recv(10), b"")
        self.assertLess(time.time() - t0, 2)
        s.close()

    def test_bytes_flow_through_tunnel(self):
        p = self._phone()
        info = self.server.wait_for_phone(timeout=5)
        self.assertIsNotNone(info)
        self.assertTrue(p.pinned_ok)
        self.assertEqual(info["name"], "FakePhone")
        self.assertEqual(info["local_port"], self.local_port)
        payload = bytes(range(256)) * 4096  # 1 МіБ
        s = self._local()
        got = bytearray()

        def reader():
            while len(got) < len(payload):
                chunk = s.recv(65536)
                if not chunk:
                    break
                got.extend(chunk)
        t = threading.Thread(target=reader)
        t.start()
        s.sendall(payload)
        t.join(timeout=10)
        self.assertEqual(bytes(got), payload)
        s.close()
        # два паралельні adb-з'єднання — два окремі data-канали
        a, b = self._local(), self._local()
        a.sendall(b"AAA")
        b.sendall(b"BBB")
        self.assertEqual(a.recv(3), b"AAA")
        self.assertEqual(b.recv(3), b"BBB")
        a.close()
        b.close()

    def test_wrong_secret_is_rejected(self):
        p = self._phone(wrong_secret=True)
        self.assertIsNone(self.server.wait_for_phone(timeout=1.5))
        self.assertEqual(p.auth_result, "err")

    def test_adbd_unreachable_reports_fail(self):
        self._phone(adbd_port=_free_port())
        self.assertIsNotNone(self.server.wait_for_phone(timeout=5))
        s = self._local()
        self.assertEqual(s.recv(10), b"")
        s.close()
        time.sleep(0.2)
        self.assertEqual(self.server.last_fail.get(self.dev["id"]), "adbd not reachable")
        self.assertTrue(any(k == "open_failed" for k, _ in self.events))

    def test_rtt_and_disconnect_event(self):
        p = self._phone()
        self.assertIsNotNone(self.server.wait_for_phone(timeout=5))
        for _ in range(50):
            if self.server.rtt_ms(self.dev["id"]) is not None:
                break
            time.sleep(0.05)
        self.assertIsNotNone(self.server.rtt_ms(self.dev["id"]))
        p.stop()
        self.phones.remove(p)
        for _ in range(50):
            if any(k == "phone_disconnected" for k, _ in self.events):
                break
            time.sleep(0.05)
        self.assertEqual(self.server.connected(), [])


class RemoteFlowTest(unittest.TestCase):
    """Сценарії лаунчера (--tunnel-pair / --tunnel) з підміненими adb і scrcpy."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.state = tunnel.TunnelState(self.dir / "tunnel")
        self.cmds = []

    def tearDown(self):
        self._tmp.cleanup()

    def _args(self, **kw):
        import argparse
        base = dict(tunnel_port=_free_port(), tunnel_host="", no_upnp=True, no_scrcpy=False,
                    quality="auto", pick="")
        base.update(kw)
        return argparse.Namespace(**base)

    def _fake_run(self, cmd, timeout=30, **kw):
        self.cmds.append(cmd)
        tail = " ".join(cmd[3:]) if cmd[:2] == ["adb", "-s"] else ""
        if "ro.product.model" in tail:
            return 0, "Pixel 9\n"
        if tail.startswith("install"):
            return 0, "Performing Streamed Install\nSuccess\n"
        return 0, ""

    def test_pair_installs_sends_link_and_enables_tcpip(self):
        from unittest import mock
        from scrcpy_wifi import remote
        apk = self.dir / "app.apk"
        apk.write_bytes(b"apk")
        with mock.patch.object(remote, "TunnelState", lambda: self.state), \
                mock.patch.object(remote.shutil, "which", lambda n: n), \
                mock.patch.object(remote, "run", self._fake_run), \
                mock.patch.object(remote, "adb_devices", lambda: [("192.168.1.7:5555", "device", "tcp"),
                                                                  ("ABC123", "device", "usb")]), \
                mock.patch.object(remote, "find_apk", lambda: apk), \
                mock.patch.object(remote, "global_ipv6_addresses", lambda: []), \
                mock.patch.object(remote, "lan_ipv4_address", lambda: "192.168.1.10"):
            rc = remote.app_pair_main(self._args(tunnel_host="home.example.net"))
        self.assertEqual(rc, 0)
        devs = self.state.devices()
        self.assertEqual(len(devs), 1)
        self.assertEqual(devs[0]["name"], "Pixel 9")
        self.assertEqual(devs[0]["hosts"], ["home.example.net", "192.168.1.10"])
        flat = [" ".join(c) for c in self.cmds]
        self.assertTrue(all("-s ABC123" in c for c in flat if c.startswith("adb -s")))  # USB першим
        self.assertTrue(any("install -r" in c for c in flat))
        am = next(c for c in self.cmds if any("am start" in str(x) for x in c))
        link = am[-1].split("-d '", 1)[1].rstrip("'")
        cfg = tunnel.parse_pairing_link(link)
        self.assertEqual(cfg["dev"], devs[0]["id"])
        self.assertEqual(cfg["hosts"], ["home.example.net", "192.168.1.10"])
        self.assertTrue(any(c[-2:] == ["tcpip", "5555"] for c in self.cmds))

    def test_repair_same_phone_keeps_one_entry(self):
        """Повторне спарювання (після ребуту) того самого телефону: той самий запис,
        ключ і локальний порт, оновлені адреси ПК. Інший телефон — новий запис."""
        from unittest import mock
        from scrcpy_wifi import remote
        apk = self.dir / "app.apk"
        apk.write_bytes(b"apk")
        serialno = {"v": "R58M123ABC"}

        def fake_run(cmd, timeout=30, **kw):
            if "ro.serialno" in " ".join(cmd):
                self.cmds.append(cmd)
                return 0, serialno["v"] + "\n"
            return self._fake_run(cmd, timeout, **kw)

        def pair(lan):
            with mock.patch.object(remote, "TunnelState", lambda: self.state), \
                    mock.patch.object(remote.shutil, "which", lambda n: n), \
                    mock.patch.object(remote, "run", fake_run), \
                    mock.patch.object(remote, "adb_devices", lambda: [("ABC123", "device", "usb")]), \
                    mock.patch.object(remote, "find_apk", lambda: apk), \
                    mock.patch.object(remote, "global_ipv6_addresses", lambda: []), \
                    mock.patch.object(remote, "lan_ipv4_address", lambda: lan):
                return remote.app_pair_main(self._args())

        self.assertEqual(pair("192.168.1.10"), 0)
        first = self.state.devices()
        self.assertEqual(pair("192.168.1.20"), 0)
        again = self.state.devices()
        self.assertEqual(len(again), 1)
        for key in ("id", "secret", "local_port"):
            self.assertEqual(again[0][key], first[0][key])
        self.assertEqual(again[0]["hosts"], ["192.168.1.20"])
        serialno["v"] = "OTHER999"
        self.assertEqual(pair("192.168.1.20"), 0)
        devs = self.state.devices()
        self.assertEqual(len(devs), 2)
        self.assertNotEqual(devs[0]["local_port"], devs[1]["local_port"])

    def test_download_apk_prefers_this_version_and_checks_the_file(self):
        import io
        import zipfile
        from unittest import mock
        from scrcpy_wifi import remote
        good = io.BytesIO()
        with zipfile.ZipFile(good, "w") as z:
            z.writestr("AndroidManifest.xml", b"x")
        asked = []

        def fake_json(url, timeout=15):
            asked.append(url)
            if url.endswith("/tags/v9.9.9"):
                return {"tag_name": "v9.9.9", "assets": [
                    {"name": "scrcpy-wifi-module-win64.zip", "browser_download_url": "u0", "size": 1},
                    {"name": "scrcpy-wifi-tunnel.apk", "browser_download_url": "u1", "size": 4096}]}
            raise AssertionError("latest should not be needed")

        def fake_dl(url, dest, timeout=120):
            self.assertEqual(url, "u1")
            Path(dest).write_bytes(good.getvalue())

        cache = self.dir / "cache"
        with mock.patch.object(remote, "TUNNEL_DIR", cache), \
                mock.patch.object(remote, "local_apks", lambda: []), \
                mock.patch.object(remote, "_current_version", lambda: "9.9.9"), \
                mock.patch.object(remote, "_http_get_json", fake_json), \
                mock.patch.object(remote, "_download", fake_dl):
            path = remote.download_apk()
            self.assertEqual(path, cache / "scrcpy-wifi-tunnel.apk")
            self.assertEqual(remote.find_apk(), path)  # далі береться з кешу, без мережі
            # програму на ПК оновили: стара програма для телефону вже не підходить...
            with mock.patch.object(remote, "_current_version", lambda: "10.0.0"):
                self.assertIsNone(remote.find_apk())
                # ...але без інтернету краще вона, ніж нічого
                with mock.patch.object(remote, "download_apk", lambda: None):
                    self.assertEqual(remote.obtain_apk(auto_yes=True), path)
        self.assertEqual(len(asked), 1)

    def test_download_apk_rejects_non_apk_and_falls_back(self):
        from unittest import mock
        from scrcpy_wifi import remote

        def fake_json(url, timeout=15):
            if "/tags/" in url:
                raise OSError("404")
            return {"tag_name": "v1", "assets": [{"name": "scrcpy-wifi-tunnel.apk",
                                                  "browser_download_url": "u", "size": 1}]}
        with mock.patch.object(remote, "TUNNEL_DIR", self.dir / "c2"), \
                mock.patch.object(remote, "_current_version", lambda: "1.0.0"), \
                mock.patch.object(remote, "_http_get_json", fake_json), \
                mock.patch.object(remote, "_download",
                                  lambda u, d, timeout=120: Path(d).write_bytes(b"<html>")):
            self.assertIsNone(remote.download_apk())
        self.assertFalse((self.dir / "c2" / "scrcpy-wifi-tunnel.apk").exists())

    def test_pair_fails_clearly_when_app_missing_and_download_fails(self):
        from unittest import mock
        from scrcpy_wifi import remote
        with mock.patch.object(remote, "TunnelState", lambda: self.state), \
                mock.patch.object(remote.shutil, "which", lambda n: n), \
                mock.patch.object(remote, "run", self._fake_run), \
                mock.patch.object(remote, "adb_devices", lambda: [("ABC123", "device", "usb")]), \
                mock.patch.object(remote, "find_apk", lambda: None), \
                mock.patch.object(remote, "download_apk", lambda: None), \
                mock.patch.object(remote, "TUNNEL_DIR", self.dir / "empty"), \
                mock.patch.object(remote, "global_ipv6_addresses", lambda: []), \
                mock.patch.object(remote, "lan_ipv4_address", lambda: "192.168.1.10"):
            rc = remote.app_pair_main(self._args(yes=True))
        self.assertEqual(rc, 1)
        self.assertFalse(any("am start" in " ".join(map(str, c)) for c in self.cmds))
        self.assertEqual(self.state.devices(), [])  # невдала спроба не лишає запису

    def test_pair_with_unmatched_pick_stops(self):
        from unittest import mock
        from scrcpy_wifi import remote
        for main in (remote.app_pair_main, remote.ts_pair_main):
            with mock.patch.object(remote, "TunnelState", lambda: self.state), \
                    mock.patch.object(remote.shutil, "which", lambda n: n), \
                    mock.patch.object(remote.tailscale, "status", lambda: None), \
                    mock.patch.object(remote, "run", self._fake_run), \
                    mock.patch.object(remote, "adb_devices", lambda: [("ABC123", "device", "usb")]):
                self.assertEqual(main(self._args(pick="OTHER")), 2)
        self.assertFalse(any(c[:2] == ["adb", "-s"] for c in self.cmds))  # чужий телефон не чіпали
        self.assertEqual(self.state.devices(), [])

    def test_serve_pick(self):
        from unittest import mock
        from scrcpy_wifi import remote
        a, b = self.state.new_device("Pixel 9"), self.state.new_device("Galaxy")
        devs = self.state.devices()
        for pick in ("galaxy", b["id"], str(b["local_port"]), f"127.0.0.1:{b['local_port']}"):
            self.assertEqual(remote._match_paired(devs, pick)["id"], b["id"])
        with mock.patch.object(remote, "TunnelState", lambda: self.state), \
                mock.patch.object(remote.shutil, "which", lambda n: n):
            self.assertEqual(remote.app_serve_main(self._args(pick="nope")), 2)

        class Fake:
            _phone_event = threading.Event()

            def connected(self):
                return [{"id": a["id"]}]
        wait = tunnel.TunnelServer.wait_for_phone
        self.assertEqual(wait(Fake(), timeout=0.1)["id"], a["id"])
        self.assertIsNone(wait(Fake(), timeout=0.1, dev_id=b["id"]))

    def test_pairing_link_is_masked_in_log(self):
        from scrcpy_wifi import common
        text = common.mask_secrets("am start -d 'scrcpywifi://pair?v=1&k=SECRET&r=h:1:PASS' -n x")
        self.assertEqual(text, "am start -d 'scrcpywifi://pair?***' -n x")

    @unittest.skipIf(os.name == "nt", "права доступу — лише Linux/macOS")
    def test_secret_files_are_private(self):
        self.state.ensure_cert()
        self.state.new_device("x")
        for p in (self.state.key_path, self.state.devices_path):
            self.assertEqual(p.stat().st_mode & 0o777, 0o600)

    def test_serve_without_pairing_explains(self):
        from unittest import mock
        from scrcpy_wifi import remote
        with mock.patch.object(remote, "TunnelState", lambda: self.state), \
                mock.patch.object(remote.shutil, "which", lambda n: n):
            self.assertEqual(remote.app_serve_main(self._args()), 2)

    def test_serve_waits_for_phone_and_starts_scrcpy(self):
        import functools
        from unittest import mock
        from scrcpy_wifi import remote
        fp = self.state.ensure_cert()
        dev = self.state.new_device("Pixel 9")
        local_port = _free_port()
        self.state.update(dev["id"], local_port=local_port)
        args = self._args()
        echo = EchoServer()
        started = {}

        def fake_scrcpy(cmd, ip=None, port=None, **kw):
            started["cmd"], started["ip"], started["port"] = cmd, ip, port
            # під час "роботи scrcpy" тунель справді возить байти до adbd телефону
            with socket.create_connection(("127.0.0.1", local_port), timeout=5) as s:
                s.sendall(b"CNXN")
                started["echo"] = s.recv(4)
            return 0

        result = {}
        with mock.patch.object(remote, "TunnelState", lambda: self.state), \
                mock.patch.object(remote, "TunnelServer",
                                  functools.partial(tunnel.TunnelServer, bind_host="127.0.0.1")), \
                mock.patch.object(remote.shutil, "which", lambda n: n), \
                mock.patch.object(remote, "run", self._fake_run), \
                mock.patch.object(remote, "adb_connect_fast", lambda ip, port, timeout=5.0: True), \
                mock.patch.object(remote, "run_scrcpy_supervised", fake_scrcpy):
            t = threading.Thread(target=lambda: result.setdefault("rc", remote.app_serve_main(args)))
            t.start()
            time.sleep(0.5)
            phone = FakePhone(tunnel.pairing_link(dev, ["127.0.0.1"], args.tunnel_port, fp),
                              echo.port)
            phone.start()
            t.join(timeout=15)
            phone.stop()
        echo.close()
        self.assertEqual(result.get("rc"), 0)
        self.assertEqual(started["cmd"][:3], ["scrcpy", "-s", f"127.0.0.1:{local_port}"])
        self.assertIn("-b", started["cmd"])  # інтернет: не вище профілю medium
        self.assertEqual((started["ip"], started["port"]), ("127.0.0.1", local_port))
        self.assertEqual(started["echo"], b"CNXN")
        self.assertIn(["adb", "disconnect", f"127.0.0.1:{local_port}"], self.cmds)


TS_STATUS = {
    "BackendState": "Running",
    "Self": {"HostName": "DESKTOP", "OS": "windows", "TailscaleIPs": ["100.64.0.1", "fd7a::1"],
             "Online": True},
    "Peer": {
        "k1": {"HostName": "samsung-sm-a346e", "DNSName": "samsung-sm-a346e.tail1.ts.net.",
               "OS": "android", "TailscaleIPs": ["100.101.1.2", "fd7a::2"], "Online": True,
               "CurAddr": "", "Relay": "fra"},
        "k2": {"HostName": "old-pixel", "OS": "android", "TailscaleIPs": ["100.101.1.3"],
               "Online": False},
        "k3": {"HostName": "laptop", "OS": "linux", "TailscaleIPs": ["100.101.1.4"], "Online": True,
               "CurAddr": "1.2.3.4:41641"},
    },
}


class TailscaleTest(unittest.TestCase):
    def test_parse_status(self):
        st = tailscale.parse_status(TS_STATUS)
        self.assertEqual(st["state"], "Running")
        self.assertEqual(st["self"]["ip"], "100.64.0.1")
        self.assertEqual([p["name"] for p in st["peers"]], ["laptop", "samsung-sm-a346e", "old-pixel"])
        phone = st["peers"][1]
        self.assertEqual((phone["os"], phone["ip"], phone["online"], phone["direct"]),
                         ("android", "100.101.1.2", True, False))
        self.assertTrue(st["peers"][0]["direct"])
        self.assertEqual([p["ip"] for p in tailscale.android_peers(st, online_only=True)], ["100.101.1.2"])

    def test_pick_phone(self):
        st = tailscale.parse_status(TS_STATUS)
        self.assertEqual(tailscale.pick_phone(st)["ip"], "100.101.1.2")          # єдиний онлайн
        self.assertEqual(tailscale.pick_phone(st, pick="old-pix")["ip"], "100.101.1.3")
        self.assertEqual(tailscale.pick_phone(st, pick="100.101.1.4")["name"], "laptop")
        self.assertIsNone(tailscale.pick_phone(st, pick="nope"))
        two = dict(TS_STATUS, Peer=dict(TS_STATUS["Peer"], k2=dict(TS_STATUS["Peer"]["k2"], Online=True)))
        st2 = tailscale.parse_status(two)
        self.assertIsNone(tailscale.pick_phone(st2))                             # двоє — не вгадуємо
        self.assertEqual(tailscale.pick_phone(st2, known_ips=["100.101.1.3"])["name"], "old-pixel")

    def test_state_hints(self):
        self.assertEqual(tailscale.state_hint(tailscale.parse_status(TS_STATUS)), "")
        self.assertIn("not signed in", tailscale.state_hint(
            tailscale.parse_status({"BackendState": "NeedsLogin", "AuthURL": "https://login.tailscale.com/a/x"})))
        self.assertIn("turned off", tailscale.state_hint(tailscale.parse_status({"BackendState": "Stopped"})))
        self.assertIn("not installed", tailscale.state_hint(None))

    def test_phone_ip_prefers_tun_over_carrier_cgnat(self):
        out = """1: lo: <LOOPBACK,UP> mtu 65536
    inet 127.0.0.1/8 scope host lo
14: rmnet_data2: <UP,LOWER_UP> mtu 1500
    inet 100.80.12.7/30 scope global rmnet_data2
40: tun0: <POINTOPOINT,UP,LOWER_UP> mtu 1280
    inet 100.101.1.2/32 scope global tun0
"""
        self.assertEqual(tailscale.phone_ip_from_adb(out), "100.101.1.2")
        self.assertEqual(tailscale.phone_ip_from_adb(out.split("40: tun0")[0]), "")

    def test_ping_parse(self):
        from unittest import mock
        text = ("pong from phone (100.101.1.2) via DERP(fra) in 63ms\n"
                "pong from phone (100.101.1.2) via 5.6.7.8:41641 in 21ms\n")
        with mock.patch.object(tailscale, "_run", lambda cli, a, timeout=10: (0, text, "")):
            self.assertEqual(tailscale.ping_ms("100.101.1.2", cli="ts"), (21, "direct"))
        with mock.patch.object(tailscale, "_run", lambda cli, a, timeout=10: (1, "", "timeout")):
            self.assertEqual(tailscale.ping_ms("100.101.1.2", cli="ts"), (None, ""))


class TailscaleFlowTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.ts_file = Path(self._tmp.name) / "tailscale.json"
        self.cmds = []

    def tearDown(self):
        self._tmp.cleanup()

    def _args(self, **kw):
        import argparse
        base = dict(pick="", no_scrcpy=False, quality="auto", tunnel_app=False, yes=False)
        base.update(kw)
        return argparse.Namespace(**base)

    def _fake_run(self, cmd, timeout=30, **kw):
        self.cmds.append(cmd)
        tail = " ".join(cmd[3:]) if cmd[:2] == ["adb", "-s"] else ""
        if "ro.product.model" in tail:
            return 0, "SM-A346E\n"
        if tail.startswith("shell pm path com.tailscale.ipn"):
            return 0, "package:/data/app/base.apk\n"
        if tail.startswith("shell ip -4 addr"):
            return 0, "40: tun0: <UP>\n    inet 100.101.1.2/32 scope global tun0\n"
        return 0, ""

    def test_dispatch(self):
        from unittest import mock
        from scrcpy_wifi import remote
        with mock.patch.object(remote.tailscale, "find_cli", lambda: "ts"):
            self.assertTrue(remote.use_tailscale(self._args()))
            self.assertFalse(remote.use_tailscale(self._args(tunnel_app=True)))
        with mock.patch.object(remote.tailscale, "find_cli", lambda: None):
            self.assertFalse(remote.use_tailscale(self._args()))

    def test_pair_checks_phone_and_enables_tcpip(self):
        from unittest import mock
        from scrcpy_wifi import remote
        with mock.patch.object(remote, "TS_FILE", self.ts_file), \
                mock.patch.object(remote.shutil, "which", lambda n: n), \
                mock.patch.object(remote, "run", self._fake_run), \
                mock.patch.object(remote, "adb_devices", lambda: [("RFCX20", "device", "usb")]), \
                mock.patch.object(remote.tailscale, "status",
                                  lambda cli=None: tailscale.parse_status(TS_STATUS)):
            rc = remote.ts_pair_main(self._args())
            self.assertEqual(rc, 0)
            self.assertEqual(remote._ts_known()[0]["ip"], "100.101.1.2")
        self.assertTrue(any(c[-2:] == ["tcpip", "5555"] for c in self.cmds))
        self.assertFalse(any("market://" in " ".join(c) for c in self.cmds))

    def test_pair_opens_store_when_tailscale_missing_on_phone(self):
        from unittest import mock
        from scrcpy_wifi import remote

        def run_no_app(cmd, timeout=30, **kw):
            if "pm path com.tailscale.ipn" in " ".join(cmd):
                self.cmds.append(cmd)
                return 0, ""
            if "ip -4 addr" in " ".join(cmd):
                self.cmds.append(cmd)
                return 0, ""
            return self._fake_run(cmd, timeout)
        with mock.patch.object(remote, "TS_FILE", self.ts_file), \
                mock.patch.object(remote.shutil, "which", lambda n: n), \
                mock.patch.object(remote, "run", run_no_app), \
                mock.patch.object(remote, "adb_devices", lambda: [("RFCX20", "device", "usb")]), \
                mock.patch.object(remote.tailscale, "status",
                                  lambda cli=None: tailscale.parse_status(TS_STATUS)):
            self.assertEqual(remote.ts_pair_main(self._args()), 2)
        self.assertTrue(any("market://details?id=com.tailscale.ipn" in " ".join(c) for c in self.cmds))
        self.assertTrue(any(c[-2:] == ["tcpip", "5555"] for c in self.cmds))

    def test_serve_connects_and_starts_scrcpy(self):
        from unittest import mock
        from scrcpy_wifi import remote
        started, recorded = {}, []

        def fake_scrcpy(cmd, ip=None, port=None, **kw):
            started.update(cmd=cmd, ip=ip, port=port)
            return 0
        with mock.patch.object(remote, "TS_FILE", self.ts_file), \
                mock.patch.object(remote.shutil, "which", lambda n: n), \
                mock.patch.object(remote, "run", self._fake_run), \
                mock.patch.object(remote.tailscale, "ping_ms", lambda ip, cli=None: (63, "relay DERP(fra)")), \
                mock.patch.object(remote, "adb_connect_fast", lambda ip, port, timeout=5.0: True), \
                mock.patch.object(remote, "record_connection", lambda *a: recorded.append(a)), \
                mock.patch.object(remote, "run_scrcpy_supervised", fake_scrcpy):
            rc = remote.ts_serve_main(self._args(), tailscale.parse_status(TS_STATUS))
        self.assertEqual(rc, 0)
        self.assertEqual(started["cmd"][:3], ["scrcpy", "-s", "100.101.1.2:5555"])
        self.assertIn("-b", started["cmd"])  # RTT 63 мс -> профіль medium
        self.assertEqual((started["ip"], started["port"]), ("100.101.1.2", 5555))
        self.assertEqual(recorded[0][:2], ("100.101.1.2", 5555))
        self.assertIn(["adb", "disconnect", "100.101.1.2:5555"], self.cmds)

    def test_serve_refuses_when_pc_not_signed_in(self):
        from unittest import mock
        from scrcpy_wifi import remote
        with mock.patch.object(remote.shutil, "which", lambda n: n):
            rc = remote.ts_serve_main(self._args(), tailscale.parse_status({"BackendState": "NeedsLogin"}))
        self.assertEqual(rc, 2)


class UpnpParseTest(unittest.TestCase):
    DESC = b"""<?xml version="1.0"?>
<root xmlns="urn:schemas-upnp-org:device-1-0">
 <device><deviceType>urn:schemas-upnp-org:device:InternetGatewayDevice:1</deviceType>
  <deviceList><device><deviceType>urn:schemas-upnp-org:device:WANDevice:1</deviceType>
   <deviceList><device><deviceType>urn:schemas-upnp-org:device:WANConnectionDevice:1</deviceType>
    <serviceList><service>
     <serviceType>urn:schemas-upnp-org:service:WANIPConnection:1</serviceType>
     <controlURL>/ctl/IPConn</controlURL>
    </service></serviceList>
   </device></deviceList>
  </device></deviceList>
 </device>
</root>"""

    def test_ssdp_location(self):
        data = b"HTTP/1.1 200 OK\r\nCACHE-CONTROL: max-age=120\r\nLocation: http://192.168.1.1:5000/rootDesc.xml\r\n\r\n"
        self.assertEqual(upnp.parse_ssdp_location(data), "http://192.168.1.1:5000/rootDesc.xml")
        self.assertEqual(upnp.parse_ssdp_location(b"HTTP/1.1 200 OK\r\n\r\n"), "")

    def test_description(self):
        url, stype = upnp.parse_description(self.DESC, "http://192.168.1.1:5000/rootDesc.xml")
        self.assertEqual(url, "http://192.168.1.1:5000/ctl/IPConn")
        self.assertEqual(stype, "urn:schemas-upnp-org:service:WANIPConnection:1")

    def test_soap(self):
        body = upnp.soap_body("GetExternalIPAddress", "urn:x:WANIPConnection:1", [])
        self.assertIn(b"<u:GetExternalIPAddress", body)
        fault = b"""<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body><s:Fault>
<detail><UPnPError xmlns="urn:schemas-upnp-org:control-1-0"><errorCode>718</errorCode>
<errorDescription>ConflictInMappingEntry</errorDescription></UPnPError></detail></s:Fault></s:Body></s:Envelope>"""
        self.assertEqual(upnp.parse_soap_fault(fault), (718, "ConflictInMappingEntry"))
        ok = b"""<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body>
<u:GetExternalIPAddressResponse xmlns:u="urn:x"><NewExternalIPAddress>203.0.113.7</NewExternalIPAddress>
</u:GetExternalIPAddressResponse></s:Body></s:Envelope>"""
        self.assertEqual(upnp.parse_soap_value(ok, "NewExternalIPAddress"), "203.0.113.7")

    def test_classify(self):
        self.assertEqual(upnp.classify_ip("93.184.216.34"), "public")
        self.assertEqual(upnp.classify_ip("2a01:4f8::1"), "public")
        self.assertEqual(upnp.classify_ip("100.72.1.2"), "cgnat")
        self.assertEqual(upnp.classify_ip("192.168.0.2"), "private")
        self.assertEqual(upnp.classify_ip("10.1.2.3"), "private")
        self.assertEqual(upnp.classify_ip("garbage"), "invalid")


if __name__ == "__main__":
    unittest.main()
