"""Тести чистих хелперів і розбору виводу утиліт (adb/ping/mDNS) — без мережі й телефону.

Запуск з кореня репо:  python -m unittest discover -s tests/python -v
"""
import struct
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

import subprocess  # noqa: E402

from scrcpy_wifi import adb, common, discovery, mdns, net, quality, scrcpy  # noqa: E402

# Один простір імен для зручності: тести писались проти монолітного auto_run.py.
# subprocess — спільний модуль, тому patch.object(M.subprocess, "run") діє на всі модулі.
M = types.SimpleNamespace(subprocess=subprocess)
for _mod in (common, net, mdns, adb, discovery, quality, scrcpy):
    for _name in dir(_mod):
        if not _name.startswith("__"):
            setattr(M, _name, getattr(_mod, _name))
M.subprocess = subprocess


def _completed(stdout, returncode=0):
    return types.SimpleNamespace(stdout=stdout, stderr="", returncode=returncode)


class ScanPortsTest(unittest.TestCase):
    def test_parse_scan_ports(self):
        self.assertEqual(M.parse_scan_ports("5555,37123"), [5555, 37123])
        self.assertEqual(M.parse_scan_ports("37123; 41234"), [5555, 37123, 41234])
        self.assertEqual(M.parse_scan_ports("abc,0,70000,37123,37123"), [5555, 37123])
        self.assertEqual(M.parse_scan_ports("", 5556), [5556])
        self.assertEqual(M.parse_scan_ports(None, "bad"), [5555])

    def test_get_scan_ports_order_and_dedupe(self):
        ports = M.get_scan_ports(5555, extra_ports=[37123, "41234", 5555, "x", 0],
                                 include_last=False, mdns_ports=[41234, 40000])
        self.assertEqual(ports, [5555, 37123, 41234, 40000])

    def test_split_serial(self):
        self.assertEqual(M._split_serial("192.168.1.50:37123", 5555), ("192.168.1.50", 37123))
        self.assertEqual(M._split_serial("192.168.1.50", 5555), ("192.168.1.50", 5555))
        self.assertEqual(M._split_serial("192.168.1.50:abc", 5555), ("192.168.1.50", 5555))


class ScrcpyCmdTest(unittest.TestCase):
    def args(self, scrcpy_args="--select-usb"):
        return types.SimpleNamespace(scrcpy_args=scrcpy_args)

    def test_wifi_device_uses_serial(self):
        cmd = M.build_scrcpy_cmd(self.args(), ["-b", "6M"], "192.168.1.5", 37123, False)
        self.assertEqual(cmd, ["scrcpy", "-s", "192.168.1.5:37123", "-b", "6M"])

    def test_custom_args_are_kept(self):
        cmd = M.build_scrcpy_cmd(self.args("-s abc --no-audio"), [], "192.168.1.5", 5555, False)
        self.assertEqual(cmd, ["scrcpy", "-s", "abc", "--no-audio"])

    def test_demo(self):
        cmd = M.build_scrcpy_cmd(self.args(), [], "127.0.0.1", 5555, True)
        self.assertEqual(cmd, ["scrcpy", "--select-usb"])


class QualityTest(unittest.TestCase):
    def test_profiles(self):
        self.assertEqual(M.pick_quality_profile(5, 0), "high")
        self.assertEqual(M.pick_quality_profile(40, 0), "medium")
        self.assertEqual(M.pick_quality_profile(10, 5), "medium")
        self.assertEqual(M.pick_quality_profile(120, 0), "low")
        self.assertEqual(M.pick_quality_profile(10, 30), "low")
        self.assertEqual(M.pick_quality_profile(None, 0), "high")
        self.assertEqual(M.pick_quality_profile(None, "bad"), "high")
        self.assertEqual(M.pick_quality_profile(None, 10), "medium")

    def test_profile_table_shape(self):
        for name in ("high", "medium", "low"):
            extra, jitter, label = M.QUALITY_PROFILES[name]
            self.assertIsInstance(extra, list)
            self.assertGreater(jitter, 0)
            self.assertTrue(label)

    def test_measure_link_parses_english_ping(self):
        out = (b"Reply from 192.168.1.5: bytes=32 time=12ms TTL=64\r\n"
               b"Reply from 192.168.1.5: bytes=32 time=20ms TTL=64\r\n"
               b"Reply from 192.168.1.5: bytes=32 time<1ms TTL=64\r\n"
               b"    Packets: Sent = 3, Received = 3, Lost = 0 (0% loss),\r\n"
               b"    Minimum = 0ms, Maximum = 20ms, Average = 10ms\r\n")
        with mock.patch.object(M.subprocess, "run", return_value=_completed(out)):
            r = M.measure_link("192.168.1.5")
        self.assertTrue(r["ok"])
        self.assertEqual(r["rtt_avg"], 10)
        self.assertEqual((r["rtt_min"], r["rtt_max"]), (1, 20))
        self.assertEqual(r["jitter"], 19)
        self.assertEqual(r["loss"], 0)

    def test_measure_link_parses_russian_ping_cp866(self):
        out = ("Ответ от 192.168.1.5: число байт=32 время=40мс TTL=64\r\n"
               "    Пакетов: отправлено = 1, получено = 1, потеряно = 0 (0% потерь)\r\n"
               "    Минимальное = 40мсек, Максимальное = 40 мсек, Среднее = 40 мсек\r\n").encode("cp866")
        with mock.patch.object(M.subprocess, "run", return_value=_completed(out)):
            r = M.measure_link("192.168.1.5", count=1)
        self.assertTrue(r["ok"])
        self.assertEqual(r["rtt_avg"], 40)

    def test_measure_link_parses_linux_ping(self):
        out = (b"PING 192.168.1.5 (192.168.1.5) 56(84) bytes of data.\n"
               b"64 bytes from 192.168.1.5: icmp_seq=1 ttl=64 time=4.12 ms\n"
               b"64 bytes from 192.168.1.5: icmp_seq=2 ttl=64 time=5.80 ms\n"
               b"64 bytes from 192.168.1.5: icmp_seq=3 ttl=64 time=3.95 ms\n\n"
               b"--- 192.168.1.5 ping statistics ---\n"
               b"3 packets transmitted, 3 received, 0% packet loss, time 2003ms\n"
               b"rtt min/avg/max/mdev = 3.950/4.623/5.800/0.832 ms\n")
        with mock.patch.object(M.subprocess, "run", return_value=_completed(out)):
            r = M.measure_link("192.168.1.5")
        self.assertTrue(r["ok"])
        self.assertEqual(r["rtt_avg"], 5)
        self.assertEqual((r["rtt_min"], r["rtt_max"]), (4, 6))
        self.assertEqual(r["loss"], 0)
        self.assertEqual(M.pick_quality_profile(r["rtt_avg"], r["loss"]), "high")

    def test_measure_link_linux_slow_with_loss(self):
        out = (b"64 bytes from 1.2.3.4: icmp_seq=1 ttl=64 time=120 ms\n"
               b"64 bytes from 1.2.3.4: icmp_seq=3 ttl=64 time=50.1 ms\n"
               b"3 packets transmitted, 2 received, 33.3333% packet loss, time 2003ms\n"
               b"rtt min/avg/max/mdev = 50.1/85.05/120/35 ms\n")
        with mock.patch.object(M.subprocess, "run", return_value=_completed(out)):
            r = M.measure_link("1.2.3.4")
        self.assertEqual(r["rtt_avg"], 85)
        self.assertEqual(r["loss"], 33)

    def test_measure_link_without_loss_summary_counts_replies(self):
        out = b"64 bytes from 1.2.3.4: icmp_seq=1 ttl=64 time=20 ms\n"
        with mock.patch.object(M.subprocess, "run", return_value=_completed(out)):
            r = M.measure_link("1.2.3.4", count=2)
        self.assertEqual((r["rtt_avg"], r["loss"]), (20, 50))

    def test_measure_link_no_ping(self):
        with mock.patch.object(M.subprocess, "run", side_effect=FileNotFoundError):
            r = M.measure_link("192.168.1.5")
        self.assertFalse(r["ok"])
        self.assertEqual(r["loss"], 100)


class NetHelpersTest(unittest.TestCase):
    def test_prefix_from_netmask(self):
        self.assertEqual(M._prefix_from_netmask("255.255.255.0"), 24)
        self.assertEqual(M._prefix_from_netmask("255.255.0.0"), 16)
        self.assertEqual(M._prefix_from_netmask("garbage"), 24)

    def test_decode_any(self):
        self.assertEqual(M._decode_any("вже str"), "вже str")
        self.assertEqual(M._decode_any("Привіт".encode("utf-8")), "Привіт")
        self.assertEqual(M._decode_any("Ответ".encode("cp866")), "Ответ")

    def test_usable_lan(self):
        self.assertTrue(M._is_usable_lan("192.168.1.5"))
        self.assertFalse(M._is_usable_lan("127.0.0.1"))
        self.assertFalse(M._is_usable_lan("169.254.3.4"))


class AdbParsingTest(unittest.TestCase):
    def test_adb_devices(self):
        out = ("List of devices attached\n"
               "R58M123ABC             device usb:1-1 product:x model:SM_G991B transport_id:1\n"
               "192.168.1.5:37123      device product:y model:Pixel_7 transport:tcp\n"
               "192.168.1.6:5555       offline\n"
               "emulator-5554          unauthorized\n"
               "adb-R58M-x (2)._adb-tls-connect._tcp device product:x transport_id:9\n"
               "\n")
        with mock.patch.object(M.subprocess, "run", return_value=_completed(out)):
            devs = M.adb_devices()
        self.assertEqual(devs, [
            ("R58M123ABC", "device", "usb"),
            ("192.168.1.5:37123", "device", "tcp"),
            ("192.168.1.6:5555", "offline", "tcp"),
            ("emulator-5554", "unauthorized", "emulator"),
            ("adb-R58M-x (2)._adb-tls-connect._tcp", "device", "tcp"),
        ])

    def test_adb_devices_missing_adb(self):
        with mock.patch.object(M.subprocess, "run", side_effect=FileNotFoundError):
            self.assertEqual(M.adb_devices(), [])

    def test_adb_pair_verify(self):
        ok = types.SimpleNamespace(stdout="Successfully paired to 192.168.1.5:41000", stderr="", returncode=0)
        bad = types.SimpleNamespace(stdout="", stderr="Failed: Wrong password", returncode=1)
        with mock.patch.object(M.subprocess, "run", return_value=ok) as run:
            self.assertTrue(M.adb_pair_verify("192.168.1.5", 41000, " 123456 "))
            self.assertEqual(run.call_args.kwargs["input"], "123456\n")
        with mock.patch.object(M.subprocess, "run", return_value=bad):
            self.assertFalse(M.adb_pair_verify("192.168.1.5", 41000, "000000"))

    def test_device_ready_needs_exact_port(self):
        # Телефон живий на :37000; старий порт з історії :41000 — не «підключено»
        devs = [("192.168.0.10:37000", "device", "tcp"), ("127.0.0.1:15556", "device", "tcp")]
        with mock.patch.object(adb, "adb_devices", return_value=devs):
            self.assertTrue(adb._tcp_device_ready("192.168.0.10:37000", 37000))
            self.assertFalse(adb._tcp_device_ready("192.168.0.10:41000", 41000))
            # два телефони через тунель: 15555 не той самий, що 15556
            self.assertFalse(adb._tcp_device_ready("127.0.0.1:15555", 15555))

    def test_connect_fast_stale_port_fails(self):
        devs = [("192.168.0.10:37000", "device", "tcp")]
        with mock.patch.object(adb, "adb_devices", return_value=devs), \
                mock.patch.object(adb, "run", return_value=(1, "failed to connect")):
            self.assertFalse(adb.adb_connect_fast("192.168.0.10", 41000, timeout=0.2))


def _mdns_rr(name_bytes, rtype, rdata):
    return name_bytes + struct.pack(">HHIH", rtype, 1, 120, len(rdata)) + rdata


class MdnsTest(unittest.TestCase):
    def test_encode_decode_roundtrip(self):
        enc = M._mdns_encode_name("_adb-tls-connect._tcp.local")
        name, off = M._mdns_decode_name(enc, 0)
        self.assertEqual(name, "_adb-tls-connect._tcp.local")
        self.assertEqual(off, len(enc))

    def test_query_has_both_services(self):
        q = M._mdns_build_query([M.ADB_PAIR_SVC, M.ADB_CONN_SVC])
        self.assertEqual(struct.unpack(">H", q[4:6])[0], 2)
        self.assertEqual(M._mdns_parse_packet(q), [])  # питання без відповідей

    def test_compression_pointer_and_loop_guard(self):
        pkt = b"\x00" * 12 + M._mdns_encode_name("phone.local") + b"\xc0\x0c"
        name, off = M._mdns_decode_name(pkt, 12 + len(M._mdns_encode_name("phone.local")))
        self.assertEqual(name, "phone.local")
        loop = b"\x00" * 12 + b"\xc0\x0c"  # вказівник сам на себе
        self.assertEqual(M._mdns_decode_name(loop, 12)[0], "")

    def test_parse_full_answer(self):
        svc = M._mdns_encode_name(M.ADB_CONN_SVC)
        inst = M._mdns_encode_name("adb-XYZ._adb-tls-connect._tcp.local")
        host = M._mdns_encode_name("Android-7.local")
        srv = struct.pack(">HHH", 0, 0, 37123) + host
        txt = b"\x05v=ID1"
        recs = (_mdns_rr(svc, 12, inst) + _mdns_rr(inst, 33, srv)
                + _mdns_rr(host, 1, bytes([192, 168, 1, 5])) + _mdns_rr(inst, 16, txt))
        pkt = struct.pack(">HHHHHH", 0, 0x8400, 0, 4, 0, 0) + recs
        parsed = M._mdns_parse_packet(pkt)
        self.assertEqual([r[1] for r in parsed], [12, 33, 1, 16])
        self.assertEqual(parsed[0][0], M.ADB_CONN_SVC)
        self.assertEqual(struct.unpack(">H", parsed[1][2][4:6])[0], 37123)
        self.assertEqual(parsed[2][2], bytes([192, 168, 1, 5]))

    def test_truncated_packet(self):
        self.assertEqual(M._mdns_parse_packet(b"\x00\x01"), [])
        bad = struct.pack(">HHHHHH", 0, 0, 0, 5, 0, 0) + b"\x03abc"
        self.assertEqual(M._mdns_parse_packet(bad), [])


if __name__ == "__main__":
    unittest.main()
