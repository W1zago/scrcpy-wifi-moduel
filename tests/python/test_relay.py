"""Тести власного relay: розбір адрес, посилання, і повний шлях
телефон -> relay -> ПК -> «adbd» без справжнього телефона (усе на 127.0.0.1)."""
import asyncio
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import relay_server  # noqa: E402
from scrcpy_wifi import relay, tunnel  # noqa: E402
from test_tunnel import EchoServer, FakePhone, _free_port  # noqa: E402


class RelayServerThread:
    def __init__(self, key=""):
        self.loop = asyncio.new_event_loop()
        self.relay = relay_server.Relay(key=key)
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        asyncio.run_coroutine_threadsafe(self.relay.start("127.0.0.1", 0), self.loop).result(5)
        self.port = self.relay.bound_port()

    def close(self):
        self.loop.call_soon_threadsafe(self.relay.close)
        time.sleep(0.1)
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(2)
        if not self.thread.is_alive():
            self.loop.close()


def _wait(cond, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


class AddressTest(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(relay.parse_address("vps.example.com"),
                         {"host": "vps.example.com", "port": relay.DEFAULT_RELAY_PORT, "key": ""})
        self.assertEqual(relay.parse_address("1.2.3.4:4000", "pw"), {"host": "1.2.3.4", "port": 4000, "key": "pw"})
        self.assertEqual(relay.parse_address("pw@[2001:db8::1]:4000"),
                         {"host": "2001:db8::1", "port": 4000, "key": "pw"})
        self.assertEqual(relay.parse_address("2001:db8::1")["host"], "2001:db8::1")
        self.assertEqual(relay.parse_address("tcp://h:5/")["port"], 5)
        for bad in ("", "h:0", "h:99999", "h:x", "a b:1", "[::1", "h:1,h:2"):
            with self.assertRaises(ValueError, msg=bad):
                relay.parse_address(bad)
        with self.assertRaises(ValueError):
            relay.parse_address("h:1", "bad key with spaces")

    def test_list_roundtrip_and_link(self):
        items = [relay.parse_address("k-1@a.example:1"), relay.parse_address("[::1]:2")]
        text = relay.encode_list(items)
        self.assertEqual(text, "k-1@a.example:1,[::1]:2")
        self.assertEqual(relay.decode_list(text + ",garbage@@:"), items)
        dev = {"id": "abcd", "secret": tunnel._b64u(b"s" * 32)}
        link = tunnel.pairing_link(dev, ["1.2.3.4"], 29555, "ff" * 32, relays=text)
        self.assertNotIn("'", link)
        self.assertEqual(tunnel.parse_pairing_link(link)["relays"], text)
        self.assertNotIn("r=", tunnel.pairing_link(dev, ["1.2.3.4"], 29555, "ff" * 32))

    def test_room_known_vector(self):
        # Той самий вектор перевіряє програма на телефоні (TunnelProtocolTest.kt)
        self.assertEqual(relay.room_for("ab" * 32), "48c8b156e4bf2a4323b0f0785f3d0e33")
        self.assertEqual(relay.room_for("AB" * 32), "48c8b156e4bf2a4323b0f0785f3d0e33")

    def test_store(self):
        with tempfile.TemporaryDirectory() as d:
            st = relay.RelayStore(Path(d))
            self.assertEqual(st.list(), [])
            st.add("a.example:1", "k")
            st.add("[::1]:2")
            st.add("A.example:1", "k2")  # той самий сервер — замінює
            self.assertEqual([(r["host"], r["port"], r["key"]) for r in st.list()],
                             [("::1", 2, ""), ("A.example", 1, "k2")])
            self.assertTrue(st.remove("a.example:1"))
            self.assertFalse(st.remove("a.example:1"))
            self.assertEqual(len(st.list()), 1)


class RelayEndToEndTest(unittest.TestCase):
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
        self.server = tunnel.TunnelServer(self.state, port=0, bind_host="127.0.0.1").start()
        self.echo = EchoServer()
        self.rs = RelayServerThread(key="secret-1")
        self.relay_cfg = {"host": "127.0.0.1", "port": self.rs.port, "key": "secret-1"}
        self.link = tunnel.pairing_link(self.dev, ["127.0.0.1"], 1, self.fp,
                                        relays=relay.encode_list([self.relay_cfg]))
        self.agent = None
        self.phones = []

    def tearDown(self):
        for p in self.phones:
            p.stop()
        if self.agent:
            self.agent.stop()
        self.rs.close()
        self.server.stop()
        self.echo.close()
        self.state.forget(self.dev["id"])

    def _agent(self, key="secret-1"):
        self.agent = relay.RelayAgent([dict(self.relay_cfg, key=key)], self.fp, self.server.bound_port).start()
        return self.agent

    def _phone(self):
        p = FakePhone(self.link, self.echo.port, relay=self.relay_cfg)
        self.phones.append(p)
        p.start()
        return p

    def test_probe(self):
        self.assertEqual(relay.probe(self.relay_cfg), (True, ""))
        ok, msg = relay.probe(dict(self.relay_cfg, key="wrong"))
        self.assertFalse(ok)
        self.assertIn("key", msg)
        ok, _ = relay.probe({"host": "127.0.0.1", "port": _free_port(), "key": ""})
        self.assertFalse(ok)

    def test_phone_reaches_pc_through_relay(self):
        agent = self._agent()
        self.assertTrue(_wait(lambda: list(agent.status.values())[0]["state"] == "connected"))
        p = self._phone()
        info = self.server.wait_for_phone(timeout=5)
        self.assertIsNotNone(info, "the phone did not get through the relay")
        self.assertTrue(p.pinned_ok)  # TLS тунелю — наскрізний, з сертифікатом ПК
        payload = bytes(range(256)) * 2048
        s = socket.create_connection(("127.0.0.1", self.local_port), timeout=10)
        got = bytearray()

        def reader():
            while len(got) < len(payload):
                chunk = s.recv(65536)
                if not chunk:
                    return
                got.extend(chunk)

        t = threading.Thread(target=reader)
        t.start()
        s.sendall(payload)
        t.join(15)
        s.close()
        self.assertEqual(bytes(got), payload)

    def test_wrong_key_on_pc(self):
        agent = self._agent(key="nope")
        self.assertTrue(_wait(lambda: list(agent.status.values())[0]["state"] == "error"))
        self.assertIn("key", list(agent.status.values())[0]["msg"])

    def test_phone_without_pc_gets_clear_error(self):
        async def dial():
            r, w = await asyncio.open_connection("127.0.0.1", self.rs.port)
            w.write(tunnel.encode_msg({"t": "dial", "v": 1, "room": relay.room_for(self.fp), "key": "secret-1"}))
            await w.drain()
            msg = await tunnel.read_msg(r, 5)
            w.close()
            return msg
        msg = asyncio.run(dial())
        self.assertEqual(msg["t"], "err")
        self.assertIn("not connected", msg["msg"])


if __name__ == "__main__":
    unittest.main()
