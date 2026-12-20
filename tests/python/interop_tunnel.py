"""Перевірка сумісності: Kotlin-клієнт тунелю (з android/) проти Python-сервера лаунчера.

Запуск з кореня репо (потрібні JDK 17 і Android SDK, як для збірки APK):
    python tests/python/interop_tunnel.py          # напряму до ПК
    python tests/python/interop_tunnel.py --relay  # лише через relay_server.py (адрес ПК у посиланні немає)

Що робить: піднімає TunnelServer і «adbd» (ехо-сервер), запускає Gradle-тест
TunnelClientInteropTest з посиланням спарювання, ганяє байти через локальний
порт і перевіряє, що вони повернулись без змін. Не входить у unittest discover
(ім'я не test_*), бо потребує Gradle.
"""
import os
import socket
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from scrcpy_wifi import relay, tunnel  # noqa: E402
from test_tunnel import EchoServer, _free_port  # noqa: E402


def _roundtrip(port, payload):
    s = socket.create_connection(("127.0.0.1", port), timeout=10)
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
    t.join(timeout=20)
    s.close()
    return bytes(got) == payload


def main():
    use_relay = "--relay" in sys.argv
    echo = EchoServer()
    with tempfile.TemporaryDirectory() as d:
        state = tunnel.TunnelState(Path(d))
        fp = state.ensure_cert()
        dev = state.new_device("interop")
        local_port = _free_port()
        state.update(dev["id"], local_port=local_port)
        events = []
        server = tunnel.TunnelServer(state, port=0, bind_host="127.0.0.1",
                                     on_event=lambda k, i: events.append((k, i))).start()
        agent = rs = None
        if use_relay:
            from test_relay import RelayServerThread
            rs = RelayServerThread(key="interop-key")
            relay_cfg = {"host": "127.0.0.1", "port": rs.port, "key": "interop-key"}
            agent = relay.RelayAgent([relay_cfg], fp, server.bound_port).start()
            link = tunnel.pairing_link(dev, [], server.bound_port, fp, "interop-pc",
                                       adbd_port=echo.port, relays=relay.encode_list([relay_cfg]))
            print(f"via relay 127.0.0.1:{rs.port}")
        else:
            link = tunnel.pairing_link(dev, ["127.0.0.1"], server.bound_port, fp, "interop-pc",
                                       adbd_port=echo.port)
        env = dict(os.environ, TUNNEL_TEST_LINK=link, TUNNEL_TEST_SECONDS="8")
        # За замовчуванням — Gradle wrapper проєкту (глобального gradle в PATH може не бути)
        wrapper = ROOT / "android" / ("gradlew.bat" if os.name == "nt" else "gradlew")
        gradle = os.environ.get("GRADLE") or str(wrapper)
        proc = subprocess.Popen(
            [gradle, "-p", str(ROOT / "android"), "testDebugUnitTest",
             "--tests", "com.scrcpywifi.tunnel.TunnelClientInteropTest", "--rerun-tasks",
             "--console=plain", "-i"],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            shell=(os.name == "nt"))
        out_lines = []
        threading.Thread(target=lambda: out_lines.extend(proc.stdout), daemon=True).start()
        ok = True
        info = server.wait_for_phone(timeout=240)
        if info is None:
            print("FAIL: the Kotlin client never connected")
            ok = False
        else:
            print(f"Kotlin client connected: name={info['name']} peer={info['peer']}")
            big = os.urandom(2 * 1024 * 1024)
            r1 = _roundtrip(local_port, big)
            print(f"2 MiB round trip through the Kotlin client: {'OK' if r1 else 'FAIL'}")
            results = [None, None]

            def par(i):
                results[i] = _roundtrip(local_port, bytes([i]) * 100_000)
            ts = [threading.Thread(target=par, args=(i,)) for i in range(2)]
            for t in ts:
                t.start()
            for t in ts:
                t.join()
            print(f"2 parallel connections: {'OK' if all(results) else 'FAIL'}")
            print(f"tunnel RTT: {server.rtt_ms(info['id'])} ms")
            ok = r1 and all(results)
        rc = proc.wait(timeout=300)
        if agent:
            agent.stop()
        if rs:
            rs.close()
        server.stop()
        tail = [ln.rstrip() for ln in out_lines if any(k in ln for k in (
            "connecting", "connected", "disconnected", "maxActive", "FAILED", "PASSED",
            "BUILD", "AssertionError", "Exception"))]
        print("--- gradle (filtered) ---")
        print("\n".join(tail[-25:]))
        print(f"gradle exit code: {rc}")
        echo.close()
        return 0 if ok and rc == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
