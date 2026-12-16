"""mDNS: пошук телефонів з Бездротовим налагодженням (без кабелю)."""
import socket
import time

from .common import log


MDNS_ADDR = "224.0.0.251"


MDNS_PORT = 5353


ADB_PAIR_SVC = "_adb-tls-pairing._tcp.local"


ADB_CONN_SVC = "_adb-tls-connect._tcp.local"


def _mdns_encode_name(name):
    out = b""
    for part in name.split("."):
        b = part.encode("utf-8")
        out += bytes([len(b)]) + b
    return out + b"\x00"


def _mdns_decode_name(pkt, off):
    """Декодувати DNS-ім'я з підтримкою compression-пойнтерів. Повертає (ім'я, наступний offset)."""
    labels = []
    consumed = None
    jumps = 0
    while True:
        if off >= len(pkt):
            return "", (consumed if consumed is not None else off)
        ln = pkt[off]
        if ln & 0xC0 == 0xC0:
            if off + 1 >= len(pkt):
                return "", (consumed if consumed is not None else off)
            if consumed is None:
                consumed = off + 2
            off = ((ln & 0x3F) << 8) | pkt[off + 1]
            jumps += 1
            if jumps > 16:
                return "", consumed
            continue
        if ln == 0:
            off += 1
            if consumed is None:
                consumed = off
            break
        off += 1
        if off + ln > len(pkt):
            return "", (consumed if consumed is not None else off)
        labels.append(pkt[off:off + ln])
        off += ln
    try:
        name = b".".join(labels).decode("utf-8", "replace")
    except Exception:
        name = ""
    return name, consumed


def _mdns_build_query(services):
    import struct
    hdr = struct.pack(">HHHHHH", 0, 0, len(services), 0, 0, 0)
    body = b""
    for s in services:
        body += _mdns_encode_name(s) + struct.pack(">HH", 12, 1)  # PTR, IN
    return hdr + body


def _mdns_parse_packet(pkt):
    """Розібрати mDNS-пакет, повернути список (owner_name, rtype, rdata)."""
    import struct
    if len(pkt) < 12:
        return []
    try:
        _id, _fl, qd, an, ns, ar = struct.unpack(">HHHHHH", pkt[:12])
    except Exception:
        return []
    off = 12
    try:
        for _ in range(qd):
            _, off = _mdns_decode_name(pkt, off)
            off += 4
        recs = []
        for _ in range(an + ns + ar):
            if off + 10 > len(pkt):
                break
            name, off = _mdns_decode_name(pkt, off)
            rtype, _rc, _ttl, rdlen = struct.unpack(">HHIH", pkt[off:off + 10])
            off += 10
            rdata = pkt[off:off + rdlen]
            off += rdlen
            recs.append((name, rtype, rdata))
        return recs
    except Exception:
        return []


def mdns_discover_adb(timeout=2.5):
    """Знайти телефони з Бездротовим налагодженням через mDNS (без кабелю, без скану портів).

    Повертає список dict: {kind: 'pair'|'connect', instance, host, port, ips, txt}.
    """
    import struct
    query = _mdns_build_query([ADB_PAIR_SVC, ADB_CONN_SVC])
    inst = {}      # (kind, instance) -> dict
    host_ips = {}  # lower(host) -> [ip]
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    except Exception as e:
        log(f"mDNS: no UDP socket: {e}")
        return []
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("", MDNS_PORT))
        except OSError:
            log("mDNS: port 5353 is busy with another app - Wi-Fi auto-discovery is impossible, will offer manual entry.")
            return []
        try:
            mreq = socket.inet_aton(MDNS_ADDR) + socket.inet_aton("0.0.0.0")
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
        except OSError as e:
            log(f"mDNS: failed to subscribe to multicast: {e}")
            return []
        try:
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        except OSError:
            pass
        sock.settimeout(0.5)
        deadline = time.time() + max(1.0, timeout)
        nxt_q = 0.0
        while time.time() < deadline:
            now = time.time()
            if now >= nxt_q:
                try:
                    sock.sendto(query, (MDNS_ADDR, MDNS_PORT))
                except OSError:
                    pass
                nxt_q = now + 0.8
            try:
                data, _addr = sock.recvfrom(9000)
            except socket.timeout:
                continue
            except OSError:
                break
            for name, rtype, rdata in _mdns_parse_packet(data):
                lname = name.lower()
                kind = ""
                if lname == ADB_PAIR_SVC:
                    kind = "pair"
                elif lname == ADB_CONN_SVC:
                    kind = "connect"
                if rtype == 12 and kind:  # PTR: власник=сервіс, rdata=інстанс
                    ins, _ = _mdns_decode_name(rdata, 0)
                    if ins:
                        key = (kind, ins)
                        inst.setdefault(key, {"kind": kind, "instance": ins, "host": "",
                                              "port": 0, "ips": [], "txt": []})
                elif rtype == 33:  # SRV: власник=інстанс, всередині порт і хост
                    if len(rdata) >= 6:
                        port = struct.unpack(">H", rdata[4:6])[0]
                        host, _ = _mdns_decode_name(rdata, 6)
                        for key in list(inst.keys()):
                            if key[1].lower() == lname:
                                inst[key]["port"] = port
                                inst[key]["host"] = host.rstrip(".")
                elif rtype == 1:  # A: власник=хост
                    if len(rdata) == 4:
                        ip = ".".join(str(b) for b in rdata)
                        host_ips.setdefault(lname, [])
                        if ip not in host_ips[lname]:
                            host_ips[lname].append(ip)
                elif rtype == 16:  # TXT: власник=інстанс
                    strs = []
                    i = 0
                    while i < len(rdata):
                        ln = rdata[i]
                        i += 1
                        strs.append(rdata[i:i + ln].decode("utf-8", "replace"))
                        i += ln
                    for key in list(inst.keys()):
                        if key[1].lower() == lname and strs:
                            inst[key]["txt"] = strs
        out = []
        for _key, d in inst.items():
            d["ips"] = list(host_ips.get(d["host"].lower(), []))
            if d["port"] and d["ips"]:
                out.append(d)
        # Спочатку connect (до них можна одразу), потім pair (потрібен код)
        out.sort(key=lambda d: (0 if d["kind"] == "connect" else 1, d["ips"][0]))
        return out
    finally:
        try:
            sock.close()
        except Exception:
            pass


def mdns_listen_check(timeout=8.0):
    """Діагностика: що реально чути в mDNS-ефірі (пасивне слухання + запити).

    Показує ЧОМУ автопошук не бачить телефон:
    - видно _adb-tls-* -> телефон анонсується, копайте в бік портів/adb;
    - видно чужий mDNS, але не adb -> на телефоні вимкнено Бездротове налагодження
      або телефон/ПК у різних мережах (гостьова Wi-Fi, VPN, ізоляція клієнтів);
    - повна тиша -> multicast ріже роутер або брандмауер Windows
      (тільки ручне введення IP/порту).
    """
    query = _mdns_build_query([ADB_PAIR_SVC, ADB_CONN_SVC])
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    except Exception as e:
        log(f"mDNS: no UDP socket: {e}")
        return
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("", MDNS_PORT))
        except OSError:
            log("Port 5353 is busy with another app (often Bonjour/Chrome) - "
                "cannot listen to the air. Close the browser and try again.")
            return
        try:
            mreq = socket.inet_aton(MDNS_ADDR) + socket.inet_aton("0.0.0.0")
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
        except OSError as e:
            log(f"Failed to subscribe to multicast: {e} (VPN? antivirus with firewall?)")
            return
        try:
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        except OSError:
            pass
        sock.settimeout(0.5)
        log(f"Listening to mDNS air {timeout:.0f}s... (Wireless debugging must be enabled on the phone)")
        adb_seen = {}
        other_services = set()
        pkt_count = 0
        deadline = time.time() + max(3.0, timeout)
        nxt_q = 0.0
        while time.time() < deadline:
            now = time.time()
            if now >= nxt_q:
                try:
                    sock.sendto(query, (MDNS_ADDR, MDNS_PORT))
                except OSError:
                    pass
                nxt_q = now + 1.0
            try:
                data, _addr = sock.recvfrom(9000)
            except socket.timeout:
                continue
            except OSError:
                break
            pkt_count += 1
            for name, rtype, rdata in _mdns_parse_packet(data):
                lname = name.lower()
                if rtype != 12:  # цікавлять тільки PTR-анонси сервісів
                    continue
                if lname in (ADB_PAIR_SVC, ADB_CONN_SVC):
                    ins, _ = _mdns_decode_name(rdata, 0)
                    if ins:
                        adb_seen.setdefault(lname, set()).add(ins)
                elif lname.endswith("._tcp.local") or lname.endswith("._udp.local"):
                    other_services.add(lname)
        log("")
        log(f"Heard mDNS packets: {pkt_count}.")
        if adb_seen:
            for svc in sorted(adb_seen):
                log(f"  [OK] {svc}: {len(adb_seen[svc])} announcement(s)")
                for ins in sorted(adb_seen[svc])[:5]:
                    log(f"       - {ins}")
            log("The phone is announcing - auto-discovery should see it. If not, "
                "the problem is in ports/adb, not in the network.")
        elif pkt_count:
            log("  No phone _adb-tls-* announcements, but other mDNS traffic exists:")
            for svc in sorted(other_services)[:8]:
                log(f"       - {svc}")
            log("Conclusion: multicast reaches the PC. Check on the phone:")
            log("  Settings -> Developer options -> Wireless debugging ENABLED,")
            log("  and that the PC and phone are on the SAME Wi-Fi network (not guest, no VPN).")
        else:
            log("  COMPLETE SILENCE - multicast does not reach the PC.")
            log("Conclusion: the router cuts multicast between Wi-Fi clients (AP/Client isolation),")
            log("  or Windows Firewall blocks UDP 5353, or a VPN is active.")
            log("  Fix: disable isolation in router settings / allow "
                "python in the firewall / disable VPN. Meanwhile - only manual entry.")
        log("")
    finally:
        try:
            sock.close()
        except Exception:
            pass
