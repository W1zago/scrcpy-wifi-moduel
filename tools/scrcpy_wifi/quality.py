"""Якість каналу: хотспот, замір ping, профілі scrcpy."""
import ipaddress
import os
import re
import subprocess

from .common import _decode_any, log
from .net import get_adapter_info
from .tailscale import is_tailscale_ip


HOTSPOT_SUBNET = "192.168.137.0/24"  # стандартна підмережа хотспоту/ICS Windows


def detect_hotspot(phone_ip):
    """Чи підключено телефон через роздачу з ПК (хотспот)? Повертає (так/ні, причина)."""
    reasons = []
    try:
        if phone_ip and ipaddress.ip_address(phone_ip.strip()) in ipaddress.ip_network(HOTSPOT_SUBNET):
            reasons.append(f"Phone IP {phone_ip} is in the standard Windows hotspot subnet ({HOTSPOT_SUBNET})")
    except Exception:
        pass
    try:
        for a in get_adapter_info():
            try:
                same_net = (phone_ip and ipaddress.ip_address(phone_ip.strip())
                            in ipaddress.ip_network(f"{a['ip']}/{a['prefix']}", strict=False))
            except Exception:
                same_net = False
            if not same_net:
                continue
            name = (a["adapter"] + " " + a["desc"]).lower()
            if "*" in a["adapter"]:
                reasons.append(f"interface '{a['adapter']}' - virtual sharing adapter (hosted network)")
            if "wi-fi direct" in name or "hotspot" in name or "hosted" in name:
                reasons.append(f"interface '{a['adapter']}' ({a['desc']}) - Wi-Fi sharing from the PC")
    except Exception:
        pass
    if reasons:
        return True, "; ".join(dict.fromkeys(reasons))
    return False, ""


def measure_link(ip, count=3):
    """Швидкий замір каналу до телефону: ping. Повертає dict(ok, rtt_avg, rtt_max, jitter, loss)."""
    res = {"ok": False, "rtt_avg": None, "rtt_min": None, "rtt_max": None, "jitter": None, "loss": 100}
    if os.name == "nt":
        cmd = ["ping", "-n", str(count), "-w", "800", ip]
    else:
        cmd = ["ping", "-c", str(count), "-W", "1", ip]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=15 + count * 2)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return res
    out = _decode_any(r.stdout or b"")
    # Часи відповідей: Windows 'time=5ms' / 'время=5мс' (знак може бути = або <;
    # кирилична 'м' — окремий символ, тому клас [mм]); Linux 'time=4.12 ms' (дробові)
    times = [max(1, round(float(x))) if sign == "<" else round(float(x))
             for sign, x in re.findall(r"(?:time|время)\s*([=<])\s*(\d+(?:\.\d+)?)\s*[mм]",
                                       out, re.IGNORECASE)]
    # Середнє з підсумку: Windows 'Average = 12' / 'Среднее = 12' / 'Середнє = 12';
    # Linux 'rtt min/avg/max/mdev = 3.950/4.623/5.800/0.832 ms'
    m = re.search(r"(?:Average|Средн\w*|Середн\w*)\s*=\s*(\d+)", out, re.IGNORECASE)
    ml_avg = re.search(r"min/avg/max\S*\s*=\s*[\d.]+/([\d.]+)/", out)
    # Втрати: Windows '(25% loss)' / '(25% потерь)' — відсоток у дужках;
    # Linux '3 packets transmitted, 3 received, 0% packet loss'
    ml = re.search(r"\((\d+)%", out) or re.search(r"(\d+(?:\.\d+)?)%\s+packet\s+loss", out)
    if ml:
        try:
            res["loss"] = round(float(ml.group(1)))
        except Exception:
            pass
    elif times:
        # Підсумку втрат нема, але відповіді є — рахуємо самі
        res["loss"] = max(0, round(100 * (count - len(times)) / count))
    if m:
        res["rtt_avg"] = int(m.group(1))
    elif ml_avg:
        res["rtt_avg"] = round(float(ml_avg.group(1)))
    if times:
        res["rtt_min"] = min(times)
        res["rtt_max"] = max(times)
        if res["rtt_avg"] is None:
            res["rtt_avg"] = sum(times) // len(times)
        if len(times) >= 2:
            res["jitter"] = max(abs(a - b) for a, b in zip(times, times[1:]))
        else:
            res["jitter"] = 0
    res["ok"] = res["rtt_avg"] is not None
    return res


# Профілі: (scrcpy_аргументи, jitter_ms приймача, опис)
QUALITY_PROFILES = {
    "high": ([], 30, "full quality (fast router)"),
    "medium": (["-m", "1280", "-b", "6M", "--max-fps", "30"], 60,
               "medium quality (slow/unstable link)"),
    "low": (["-m", "1024", "-b", "4M", "--max-fps", "24"], 100,
            "saver quality (very slow link, 2.4 GHz hotspot)"),
}


def pick_quality_profile(rtt_avg, loss):
    """Вибрати профіль за заміром: повертає ім'я профілю."""
    try:
        loss = int(loss)
    except Exception:
        loss = 0
    if rtt_avg is None:
        return "high" if loss == 0 else "medium"
    if rtt_avg > 80 or loss >= 25:
        return "low"
    if rtt_avg > 30 or loss > 0:
        return "medium"
    return "high"


HOTSPOT_TIPS = [
    "Enable the 5 GHz band for sharing: Settings -> Network & Internet -> Mobile hotspot -> Network band -> 5 GHz (2.4 GHz is congested and adds latency).",
    "Disable Wi-Fi power saving: Device Manager -> Network adapters -> your Wi-Fi -> Power Management -> UNCHECK 'Allow turning off this device'.",
    "Keep the phone closer to the PC and away from microwaves/Bluetooth speakers (they jam 2.4 GHz).",
    "Most stable is the same Wi-Fi router for the PC and the phone (not sharing from the PC).",
]


def decide_quality(args, adb_host, use_fake_adb):
    """Визначити профіль якості. Повертає (scrcpy_extra_args, jitter_ms).

    --quality high/medium/low = примусово; auto = заміряти якщо хотспот.
    Свій --scrcpy-args завжди поважаємо і нічого не додаємо.
    """
    if use_fake_adb:
        return [], 30
    if getattr(args, "quality", "auto") in ("medium", "low"):
        prof = args.quality
        extra, jitter, label = QUALITY_PROFILES[prof]
        log(f"Quality: {prof} (forced --quality) - {label}.")
        if args.scrcpy_args.strip() != "--select-usb":
            log("Custom --scrcpy-args take priority - leaving bitrate alone, applying only the jitter buffer.")
            return [], jitter
        return list(extra), jitter
    if getattr(args, "quality", "auto") == "high":
        return [], 30
    if args.scrcpy_args.strip() != "--select-usb":
        log("Custom --scrcpy-args given manually - leaving auto-quality alone.")
        return [], 30
    # auto
    if is_tailscale_ip(adb_host):
        prof = quality_args_for("auto", adb_host)[1]
        extra, jitter, _label = QUALITY_PROFILES[prof]
        return list(extra), jitter
    try:
        is_hs, reason = detect_hotspot(adb_host)
    except Exception:
        is_hs, reason = False, ""
    need_measure = is_hs or getattr(args, "measure", False)
    if not need_measure:
        return [], 30
    if is_hs:
        log(f"Detected internet sharing from the PC (hotspot): {reason}.")
        log("Hotspot is usually slower than a router (2.4 GHz + NAT) - measuring the link...")
    else:
        log("Measuring the link to the phone (--measure)...")
    m = measure_link(adb_host)
    if not m["ok"]:
        log("Could not measure the link (ping with no reply) - keeping full quality.")
        return [], 30
    log(f"Link: RTT avg={m['rtt_avg']}ms (min {m['rtt_min']}, max {m['rtt_max']}), "
        f"jitter ~{m['jitter']}ms, loss {m['loss']}%.")
    prof = pick_quality_profile(m["rtt_avg"], m["loss"])
    extra, jitter, label = QUALITY_PROFILES[prof]
    if prof == "high":
        log("Link is good - full quality.")
        return [], 30
    log(f"Link is weak - enabling profile '{prof}': {label}.")
    log(f"scrcpy: {' '.join(extra)}; receiver jitter buffer: {jitter}ms.")
    if is_hs:
        log("Tips to remove hotspot latency:")
        for t in HOTSPOT_TIPS:
            log(f"  • {t}")
    return list(extra), jitter


QUALITY_PRESETS = ("auto", "high", "medium", "low")


def quality_args_for(preset, ip=None, measure=None):
    """Аргументи scrcpy для профілю з вікна. auto = короткий замір ping до телефону.

    measure: функція заміру (для тестів), за замовчуванням measure_link.
    Повертає (extra_args, profile_name).
    """
    preset = (preset or "auto").strip().lower()
    if preset not in QUALITY_PRESETS:
        preset = "auto"
    if preset != "auto":
        return list(QUALITY_PROFILES[preset][0]), preset
    if not ip:
        return [], "high"
    m = (measure or measure_link)(ip)
    if is_tailscale_ip(ip):
        # Інтернет: вузьке місце — аплінк телефону, тому не вище medium (як у remote)
        prof = pick_quality_profile(m["rtt_avg"], m["loss"]) if m.get("ok") else "medium"
        if prof == "high":
            prof = "medium"
        log(f"Auto quality (Tailscale): RTT {m.get('rtt_avg')}ms -> '{prof}'.")
        return list(QUALITY_PROFILES[prof][0]), prof
    if not m.get("ok"):
        log("Auto quality: no ping reply - keeping full quality.")
        return [], "high"
    prof = pick_quality_profile(m["rtt_avg"], m["loss"])
    log(f"Auto quality: RTT {m['rtt_avg']}ms, loss {m['loss']}% -> '{prof}'.")
    return list(QUALITY_PROFILES[prof][0]), prof
