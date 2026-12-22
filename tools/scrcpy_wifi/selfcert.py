"""Самопідписаний TLS-сертифікат (RSA-2048) лише стандартною бібліотекою.

Лаунчер не має залежностей від pip, а ssl зі стандартної бібліотеки вміє
тільки ЗАВАНТАЖУВАТИ сертифікат, але не створювати його. Тому тут мінімальний
кодувальник DER + генерація ключа RSA. Підпис сертифіката робиться один раз;
сам TLS (рукостискання, шифрування) далі робить OpenSSL всередині ssl.

Телефон не перевіряє ланцюжок довіри: він звіряє SHA-256 відбиток сертифіката
з тим, що отримав під час спарювання (certificate pinning).
"""
import base64
import datetime
import hashlib
import secrets

from .common import write_private

_SMALL_PRIMES = [p for p in range(3, 2000, 2) if all(p % d for d in range(3, int(p ** 0.5) + 1, 2))]


def _is_probable_prime(n, rounds=40):
    if n < 2:
        return False
    for p in _SMALL_PRIMES:
        if n % p == 0:
            return n == p
    d, r = n - 1, 0
    while d % 2 == 0:
        d //= 2
        r += 1
    for _ in range(rounds):
        a = secrets.randbelow(n - 3) + 2
        x = pow(a, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(r - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def _random_prime(bits):
    while True:
        # два старші біти = 1, щоб добуток мав рівно 2*bits біт; молодший = непарне
        n = secrets.randbits(bits) | (3 << (bits - 2)) | 1
        if _is_probable_prime(n):
            return n


def generate_rsa_key(bits=2048, e=65537):
    """-> dict(n, e, d, p, q). bits — розмір модуля."""
    while True:
        p = _random_prime(bits // 2)
        q = _random_prime(bits // 2)
        if p == q:
            continue
        phi = (p - 1) * (q - 1)
        try:
            d = pow(e, -1, phi)
        except ValueError:
            continue  # e не взаємно просте з phi — беремо інші прості
        if p < q:
            p, q = q, p
        return {"n": p * q, "e": e, "d": d, "p": p, "q": q}


# ---- DER ----

def _len(n):
    if n < 0x80:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def _tlv(tag, body):
    return bytes([tag]) + _len(len(body)) + body


def _int(v):
    b = v.to_bytes(max(1, (v.bit_length() + 8) // 8), "big")  # +1 біт: знак завжди 0
    return _tlv(0x02, b)


def _seq(*items):
    return _tlv(0x30, b"".join(items))


def _set(*items):
    return _tlv(0x31, b"".join(items))


def _oid(dotted):
    parts = [int(x) for x in dotted.split(".")]
    body = bytes([parts[0] * 40 + parts[1]])
    for p in parts[2:]:
        chunk = [p & 0x7F]
        p >>= 7
        while p:
            chunk.append(0x80 | (p & 0x7F))
            p >>= 7
        body += bytes(reversed(chunk))
    return _tlv(0x06, body)


_NULL = b"\x05\x00"
_OID_RSA = "1.2.840.113549.1.1.1"
_OID_SHA256_RSA = "1.2.840.113549.1.1.11"
_OID_SHA256 = "2.16.840.1.101.3.4.2.1"
_OID_CN = "2.5.4.3"


def _bitstring(b):
    return _tlv(0x03, b"\x00" + b)


def _utf8(s):
    return _tlv(0x0C, s.encode("utf-8"))


def _time(dt):
    # UTCTime до 2049 року включно, далі GeneralizedTime (RFC 5280)
    if dt.year < 2050:
        return _tlv(0x17, dt.strftime("%y%m%d%H%M%SZ").encode())
    return _tlv(0x18, dt.strftime("%Y%m%d%H%M%SZ").encode())


def _pem(label, der):
    b64 = base64.b64encode(der).decode()
    lines = [b64[i:i + 64] for i in range(0, len(b64), 64)]
    return f"-----BEGIN {label}-----\n" + "\n".join(lines) + f"\n-----END {label}-----\n"


def _sign_sha256(key, data):
    """RSASSA-PKCS1-v1_5 з SHA-256."""
    k = (key["n"].bit_length() + 7) // 8
    digest_info = _seq(_seq(_oid(_OID_SHA256), _NULL), _tlv(0x04, hashlib.sha256(data).digest()))
    em = b"\x00\x01" + b"\xff" * (k - len(digest_info) - 3) + b"\x00" + digest_info
    s = pow(int.from_bytes(em, "big"), key["d"], key["n"])
    return s.to_bytes(k, "big")


def private_key_der(key):
    """PKCS#1 RSAPrivateKey."""
    n, e, d, p, q = key["n"], key["e"], key["d"], key["p"], key["q"]
    return _seq(_int(0), _int(n), _int(e), _int(d), _int(p), _int(q),
                _int(d % (p - 1)), _int(d % (q - 1)), _int(pow(q, -1, p)))


def make_self_signed(common_name="scrcpy-wifi", days=7300, key=None, now=None):
    """-> (cert_der, key). Сертифікат v3 без розширень, підпис SHA256withRSA."""
    key = key or generate_rsa_key()
    now = now or datetime.datetime.now(datetime.timezone.utc)
    not_before = now - datetime.timedelta(days=1)  # запас на розбіжність годинників
    not_after = now + datetime.timedelta(days=days)
    name = _seq(_set(_seq(_oid(_OID_CN), _utf8(common_name))))
    spki = _seq(_seq(_oid(_OID_RSA), _NULL), _bitstring(_seq(_int(key["n"]), _int(key["e"]))))
    alg = _seq(_oid(_OID_SHA256_RSA), _NULL)
    tbs = _seq(
        _tlv(0xA0, _int(2)),                      # version v3
        _int(secrets.randbits(63) | 1),           # serial, додатний
        alg,
        name,
        _seq(_time(not_before), _time(not_after)),
        name,
        spki,
    )
    cert = _seq(tbs, alg, _bitstring(_sign_sha256(key, tbs)))
    return cert, key


def write_pem_pair(cert_path, key_path, common_name="scrcpy-wifi"):
    """Створити ключ+сертифікат у PEM-файлах. Повертає SHA-256 відбиток (hex)."""
    cert_der, key = make_self_signed(common_name)
    write_private(key_path, _pem("RSA PRIVATE KEY", private_key_der(key)))
    cert_path.write_text(_pem("CERTIFICATE", cert_der), encoding="ascii")
    return fingerprint(cert_der)


def fingerprint(cert_der):
    return hashlib.sha256(cert_der).hexdigest()


def fingerprint_of_pem(cert_path):
    text = cert_path.read_text(encoding="ascii")
    body = text.split("-----BEGIN CERTIFICATE-----")[1].split("-----END CERTIFICATE-----")[0]
    return fingerprint(base64.b64decode("".join(body.split())))
