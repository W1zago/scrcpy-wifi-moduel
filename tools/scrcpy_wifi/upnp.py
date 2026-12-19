"""UPnP IGD: відкрити порт на роутері і дізнатись зовнішню IP (лише стандартна бібліотека).

Потрібно для тунелю: телефон з мобільного інтернету підключається до ПК, тому
порт тунелю має бути доступний ззовні. Більшість домашніх роутерів дозволяють
програмам самим відкрити порт через UPnP (якщо UPnP увімкнено в налаштуваннях).
"""
import ipaddress
import re
import socket
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

SSDP_ADDR = ("239.255.255.250", 1900)
SEARCH_TARGETS = [
    "urn:schemas-upnp-org:device:InternetGatewayDevice:1",
    "urn:schemas-upnp-org:device:InternetGatewayDevice:2",
    "urn:schemas-upnp-org:service:WANIPConnection:1",
    "urn:schemas-upnp-org:service:WANIPConnection:2",
    "urn:schemas-upnp-org:service:WANPPPConnection:1",
]
WAN_SERVICES = ("WANIPConnection", "WANPPPConnection")


class UpnpError(Exception):
    def __init__(self, msg, code=None):
        super().__init__(msg)
        self.code = code


def _ssdp_request(st):
    return ("M-SEARCH * HTTP/1.1\r\n"
            f"HOST: {SSDP_ADDR[0]}:{SSDP_ADDR[1]}\r\n"
            'MAN: "ssdp:discover"\r\n'
            "MX: 2\r\n"
            f"ST: {st}\r\n\r\n").encode()


def parse_ssdp_location(data):
    """LOCATION з відповіді SSDP або ''."""
    text = data.decode("utf-8", errors="replace")
    m = re.search(r"^location:\s*(\S+)", text, re.IGNORECASE | re.MULTILINE)
    return m.group(1).strip() if m else ""


def discover_locations(timeout=2.5):
    """Розіслати M-SEARCH і зібрати адреси описів пристроїв (LOCATION)."""
    found = []
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        s.settimeout(0.3)
        for st in SEARCH_TARGETS:
            try:
                s.sendto(_ssdp_request(st), SSDP_ADDR)
            except OSError:
                pass
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                data, _ = s.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            loc = parse_ssdp_location(data)
            if loc and loc not in found:
                found.append(loc)
    finally:
        s.close()
    return found


def _local_name(tag):
    return tag.rsplit("}", 1)[-1]


def parse_description(xml_bytes, location):
    """Знайти WAN-сервіс в описі IGD. -> (control_url, service_type) або None."""
    root = ET.fromstring(xml_bytes)
    base = location
    for el in root.iter():
        if _local_name(el.tag) == "URLBase" and (el.text or "").strip():
            base = el.text.strip()
    for svc in root.iter():
        if _local_name(svc.tag) != "service":
            continue
        fields = {_local_name(c.tag): (c.text or "").strip() for c in svc}
        stype = fields.get("serviceType", "")
        if any(w in stype for w in WAN_SERVICES) and fields.get("controlURL"):
            return urllib.parse.urljoin(base, fields["controlURL"]), stype
    return None


def _local_ip_towards(url):
    """IP цього ПК в мережі роутера (джерело маршруту до хоста з url)."""
    host = urllib.parse.urlparse(url).hostname
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((host, 1900))
        return s.getsockname()[0]
    finally:
        s.close()


def soap_body(action, service_type, args):
    inner = "".join(f"<{k}>{v}</{k}>" for k, v in args)
    return ('<?xml version="1.0"?>'
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
            f'<s:Body><u:{action} xmlns:u="{service_type}">{inner}</u:{action}></s:Body>'
            '</s:Envelope>').encode()


def parse_soap_fault(xml_bytes):
    """-> (errorCode:int|None, errorDescription:str)."""
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return None, ""
    code, desc = None, ""
    for el in root.iter():
        name = _local_name(el.tag)
        if name == "errorCode":
            try:
                code = int((el.text or "").strip())
            except ValueError:
                pass
        elif name == "errorDescription":
            desc = (el.text or "").strip()
    return code, desc


def parse_soap_value(xml_bytes, field):
    root = ET.fromstring(xml_bytes)
    for el in root.iter():
        if _local_name(el.tag) == field:
            return (el.text or "").strip()
    return ""


class Gateway:
    def __init__(self, control_url, service_type, local_ip):
        self.control_url = control_url
        self.service_type = service_type
        self.local_ip = local_ip

    def _call(self, action, args, timeout=5.0):
        req = urllib.request.Request(
            self.control_url, data=soap_body(action, self.service_type, args), method="POST",
            headers={"Content-Type": 'text/xml; charset="utf-8"',
                     "SOAPAction": f'"{self.service_type}#{action}"'})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            code, desc = parse_soap_fault(e.read())
            raise UpnpError(f"{action}: {code} {desc}".strip(), code) from None
        except (urllib.error.URLError, OSError) as e:
            raise UpnpError(f"{action}: {e}") from None

    def external_ip(self):
        return parse_soap_value(self._call("GetExternalIPAddress", []), "NewExternalIPAddress")

    def add_port_mapping(self, external_port, internal_port, description, lease=3600):
        self._call("AddPortMapping", [
            ("NewRemoteHost", ""),
            ("NewExternalPort", int(external_port)),
            ("NewProtocol", "TCP"),
            ("NewInternalPort", int(internal_port)),
            ("NewInternalClient", self.local_ip),
            ("NewEnabled", 1),
            ("NewPortMappingDescription", description),
            ("NewLeaseDuration", int(lease)),
        ])

    def delete_port_mapping(self, external_port):
        self._call("DeletePortMapping", [
            ("NewRemoteHost", ""),
            ("NewExternalPort", int(external_port)),
            ("NewProtocol", "TCP"),
        ])


def find_gateway(timeout=2.5):
    """Знайти роутер з UPnP IGD. -> Gateway або None."""
    for loc in discover_locations(timeout):
        try:
            with urllib.request.urlopen(loc, timeout=3) as r:
                found = parse_description(r.read(), loc)
        except Exception:
            continue
        if found:
            try:
                local_ip = _local_ip_towards(found[0])
            except OSError:
                continue
            return Gateway(found[0], found[1], local_ip)
    return None


def classify_ip(ip):
    """'public' / 'cgnat' / 'private' / 'invalid' — чи можна до цієї адреси підключитись з інтернету."""
    try:
        a = ipaddress.ip_address((ip or "").strip())
    except ValueError:
        return "invalid"
    if a.version == 4 and a in ipaddress.ip_network("100.64.0.0/10"):
        return "cgnat"
    return "public" if a.is_global else "private"


class PortMapping:
    """Відкритий порт на роутері з поновленням оренди. Закрити — close()."""

    def __init__(self, gateway, port, description="scrcpy-wifi tunnel"):
        self.gateway = gateway
        self.port = int(port)
        self.description = description
        self.lease = 3600
        self.last_refresh = 0.0

    def open(self):
        try:
            self.gateway.add_port_mapping(self.port, self.port, self.description, self.lease)
        except UpnpError as e:
            # 725 OnlyPermanentLeasesSupported — роутер приймає тільки lease=0
            if e.code != 725:
                raise
            self.lease = 0
            self.gateway.add_port_mapping(self.port, self.port, self.description, 0)
        self.last_refresh = time.time()

    def refresh_if_needed(self):
        if self.lease and time.time() - self.last_refresh > self.lease / 2:
            self.open()

    def close(self):
        try:
            self.gateway.delete_port_mapping(self.port)
        except UpnpError:
            pass
