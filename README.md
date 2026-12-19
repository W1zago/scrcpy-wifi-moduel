# scrcpy-wifi-module

<p align="left">
  <img src="https://img.shields.io/badge/License-MIT-yellow.svg?style=flat-square" alt="License" height="20">
  <img src="https://img.shields.io/badge/Platform-Windows_%7C_Linux-blue.svg?style=flat-square" alt="Platform" height="20">
  <img src="https://img.shields.io/badge/scrcpy-compatible-brightgreen.svg?style=flat-square" alt="Scrcpy" height="20">
</p>

> **Wireless scrcpy launcher + experimental Virtual USB-over-IP bridge**  
> Finds Android phones on the network, pairs them over Wi-Fi and starts scrcpy in one click.
> The virtual USB cable layer is **experimental** (see below).

> [!WARNING]
> **Virtual USB cable (C++ `agent_receiver` / `agent_sender`, VHCI) is experimental — a proof of concept.**
> It is not used for normal screen mirroring and does not work end to end yet:
> the VHCI driver integration is disabled by default (`ENABLE_VHCI=OFF`), the phone-side
> sender is a stub, URB data is not handed to the driver, and FEC/jitter handling is incomplete.
> Everything you actually use day to day — discovery, pairing, scrcpy over Wi-Fi — works **without it**.

---

## 📌 Overview

**scrcpy-wifi-module** is an automated network transport bridge designed to eliminate physical USB tethering while using [scrcpy](https://github.com/Genymobile/scrcpy). By tunneling Android USB packets over Wi-Fi and managing low-level host device bindings, it allows seamless, low-latency screen mirroring and device control.

---

## ✨ Key Features

- ⚡ **Zero-Configuration Launcher**: Auto-detects local Android devices, handles IP lookup, and starts `scrcpy` in one step.
- 📶 **Wireless ADB Pairing (Android 11+)**: Built-in mDNS discovery for automatic pairing and instant reconnection without requiring initial USB cabling.
- 🧪 **Virtual USB Emulation (experimental)**: Proof-of-concept USB-over-IP bridge; not required and not used for normal mirroring.
- 📊 **Adaptive Streaming & Telemetry**: Dynamic network analysis (ping, jitter, loss measurement) that auto-adjusts bitrate, resolution, and frame rates for Wi-Fi hotspots or unstable networks.
- 🔄 **State Persistence**: Remembers previously paired devices for background auto-reconnect.
- 🧪 **Simulation Mode**: Integrated test environment with mock ADB daemons for testing without physical hardware.

---

## 🏗️ Principle of Operation

> [!NOTE]
> The diagrams below describe the **target design** of the virtual USB cable, which is
> **experimental** and not complete. In practice scrcpy connects to the phone over plain
> ADB-over-TCP (wireless debugging); the VHCI / URB steps are not in that path.

`scrcpy-wifi-module` orchestrates the complete lifecycle of a virtual USB-over-IP connection through three main layers: discovery & telemetry, virtual host driver emulation, and client execution.

### Architecture Overview

```mermaid
flowchart TD
    subgraph Device ["Android Device Layer"]
        ADBD["ADB Daemon (adbd)"]
        mDNS["mDNS Wireless Pairing Service"]
    end

    subgraph Network ["Transport & Telemetry Layer"]
        Discovery["Device Discovery & Pairing Manager"]
        NetworkEngine["Transport & Jitter Control Engine"]
        Telemetry["Link Metrics & Adaptive Quality Resolver"]
    end

    subgraph Host ["Windows Host Emulation Layer"]
        VHCI["Virtual USB Host Controller (VHCI)"]
        ScrcpyClient["scrcpy Client Instance"]
    end

    Device -->|Broadcasts Service| Discovery
    Discovery -->|Establishes Socket| NetworkEngine
    Telemetry -->|Monitors RTT & Loss| NetworkEngine
    NetworkEngine -->|Encapsulates URB Packets| VHCI
    VHCI -->|Exposes Virtual USB Bus| ScrcpyClient
```

### Execution & Control Workflow

When a connection is initiated, the system executes the following operational pipeline:

```mermaid
sequenceDiagram
    autonumber
    actor User
    participant App as Automation Launcher
    participant Discovery as mDNS & Wireless Resolver
    participant Transport as Network Transport Layer
    participant Driver as Virtual USB Controller
    participant Scrcpy as scrcpy Client Process

    User->>App: Launch Connection (START.bat)
    App->>Discovery: Discover Wireless Devices (mDNS/Pairing)
    Discovery-->>App: Device IP & Port Resolved
    App->>Transport: Initialize Transport & Telemetry Engine
    Transport->>Driver: Bind Virtual USB Device Descriptors
    Driver-->>App: Virtual USB Device Ready (VID_18D1)
    App->>Scrcpy: Spawn scrcpy Instance
    activate Scrcpy
    Scrcpy->>Driver: Issue USB IOCTL Bulk Requests
    Driver->>Transport: Bridge Packet Stream over Network
    Transport->>Scrcpy: Stream H.264/H.265 Frame Packets
    User->>Scrcpy: Terminate Session
    Scrcpy-->>App: Process Exit
    deactivate Scrcpy
    App->>Transport: Close Socket & Unbind Virtual USB
```

---

## 🚀 Quick Start

### Prerequisites

- **Host OS**: Windows 10/11 (64-bit) or Linux (Debian/Ubuntu, Arch — see [6. Linux](#6-linux-debianubuntu-and-arch))
- **Dependencies**:
  - `Python 3.8+`
  - `scrcpy` and `adb` available in system `PATH`
  - `Node.js LTS` (optional, only for the CyberDeck Electron window)
  - `CMake 3.15+` and a C++ compiler — **only** for the experimental virtual USB (`--experimental-usb`)

---

### Basic Usage

#### Option A: One-Click Auto Run (Recommended)

Run via launcher script (window with the phone list opens first):

```cmd
START.bat
```

```bash
./START.sh
```

Closed it without a choice — the script continues automatically in the console.
Console-only mode (never opens a window):

```cmd
START_CONSOLE.bat
```

```bash
./START_CONSOLE.sh
```

#### Option B: Advanced Command Line Interface

```powershell
# Auto-detect local phone and start scrcpy
python tools/auto_run.py

# Wireless pair via 6-digit Android code
python tools/auto_run.py --pair-code 123456

# Force quality profile (Ideal for 2.4 GHz Wi-Fi / Hotspots)
python tools/auto_run.py --quality low

# EXPERIMENTAL: build and run the C++ virtual USB agents
python tools/auto_run.py --experimental-usb

# EXPERIMENTAL: virtual USB simulation without a phone (fake adbd)
python tools/auto_run.py --mode demo
```

By default the program connects to the phone over Wi-Fi and starts plain
`scrcpy` over TCP. If Wi-Fi drops during a session, scrcpy is restarted
automatically once the phone is reachable again (the new Wireless debugging
port is picked up via mDNS); close the scrcpy window to finish.

#### In the window

- **Recent** — phones you connected before, one click to connect again
  (if the port changed after a reboot, it is found automatically).
- **Quality** — `auto` (picked from ping to the phone), `High`, `Balance`, `Speed`;
  the choice is remembered.
- Errors stay on screen with the reason and what to do
  (wrong pairing code, port closed, phone on another network, not authorized...).

#### Remote mode: phone on a different network (experimental)

Mirroring works when the phone is **not** on your Wi-Fi, for example on mobile data.
The phone can't accept connections from outside (mobile operators put it behind NAT),
so it connects **to the PC** itself: the small Android app **scrcpy-wifi tunnel**
(`android/`) opens an encrypted
tunnel to the launcher, and the launcher exposes it as `127.0.0.1:15555` for `adb`/`scrcpy`.
You don't need a VPN or any other third-party app.

This is an **optional add-on**: the app is not inside the release archives. It is a
separate release file, `scrcpy-wifi-tunnel.apk`, and `remote-pair` downloads it
from GitHub Releases the first time you need it (cached in `build/tunnel/`).
You can also download it yourself and put it there.

```bash
# Once: phone connected to this PC over USB (or the same Wi-Fi).
# Downloads + installs the app, gives it the keys and the PC address, enables `adb tcpip 5555`.
START.bat remote-pair          # ./START.sh remote-pair  |  python tools/auto_run.py --tunnel-pair

# Every time, from any network: run this on the PC, then tap "Connect" in the app.
START.bat remote               # START_REMOTE.bat  |  ./START.sh remote  |  --tunnel
```

- **The PC must be reachable from the internet** on TCP `29555` (`--tunnel-port`).
  The launcher opens the port on the router via **UPnP**, so UPnP must be on in the router settings.
  Without UPnP, forward the port manually and pass `--tunnel-host <public IP or DDNS name>`
  (use a DDNS name if your public IP changes). If your provider uses **CGNAT**
  (the launcher warns about it), IPv4 from outside won't work. Then only IPv6 can work,
  if both the provider and the router allow incoming connections.
- **After every phone reboot** Android forgets `adb tcpip`. Connect the phone once
  and run `remote-pair` again. The app shows "adb is NOT listening" when this is needed.
- **Security:** TLS with the PC certificate pinned in the app, plus a per-phone key
  (HMAC challenge). `adb` still asks for its usual RSA confirmation on the phone.
  Pairing data lives in `build/tunnel/`.
- **Quality** for internet links is capped at the `medium` profile (the phone's upload
  is the bottleneck). Force it with `--quality low|medium|high`.
- Protocol: `tools/scrcpy_wifi/tunnel.py` (docstring). Tests: `tests/python/test_tunnel.py`.
  To check the Kotlin client against the Python server, run `python tests/python/interop_tunnel.py`
  (needs JDK 17 + Android SDK).

---

## ⬇️ Download & Usage

### 1. Download

Option 1 — via git:

```cmd
git clone <repository-url>
cd scrcpy-wifi-moduel
```

Option 2 — no git: on the repository page click
**Code → Download ZIP** and unpack the archive into any folder.

### 2. What to install

| Program | Why | How to install |
|---|---|---|
| Python 3.10+ | Runs `START.bat` | From [python.org](https://www.python.org/downloads/): during setup keep **Add python.exe to PATH** checked |
| Node.js LTS | CyberDeck window (Electron UI) | From [nodejs.org](https://nodejs.org/). Without it the program works in the console |
| adb, scrcpy | Phone connection and screen | Installed **automatically**: `START.bat install` (via winget), or manually: `winget install Google.PlatformTools`, `winget install Genymobile.scrcpy` |
| cmake, C++ compiler | 🧪 Only for the experimental virtual USB (`--experimental-usb`) | `winget install Kitware.CMake` + Visual Studio Build Tools (C++) |

For the CyberDeck window, install its dependencies once
(the program offers to do it on first launch, or do it manually):

```cmd
cd ui
npm install
```

### 3. First run (new phone)

1. The phone and the PC must be on the **same Wi-Fi network**.
2. On the phone enable: **Settings → Developer options → Wireless debugging**.
3. Launch with a double-click:
   ```cmd
   START.bat
   ```
4. A **window with the phone list** opens — click yours.
5. If the phone is not paired yet, the window asks for the **6-digit code
   from its screen** (on the phone: "Pair device with pairing code").
   The code is one-time use.
6. After connecting, the scrcpy window with the picture opens automatically.

### 4. Everyday use

```cmd
START.bat
```

The list window appears **on every launch**, even if the program remembers
the last connection: want the same phone — click it, want another one —
click that one. Closed the window without a choice — the program
reconnects to the last known device by itself and continues in the console.

Handy variants:

```cmd
START.bat --scan                  :: force-show ALL devices on the network
START.bat --phone-ip 192.168.0.XX :: connect directly by IP (find it on the phone:
                                     Settings → About phone → Status)
START_CONSOLE.bat                 :: console only, never opens a window
```

### 5. Updating

No need to delete the folder and re-download the ZIP from GitHub.
Run the built-in updater explicitly (no automatic checks on startup):

```cmd
START.bat update              :: download + install the latest release
START.bat --update-check      :: only show if a newer version exists
python tools\auto_run.py --update --yes   :: no questions (for scripts)
```

Linux:

```bash
./START.sh update
./START.sh --update-check
```

How it works: the updater fetches the latest GitHub Release for your OS
(`win64.zip` / `linux.tar.gz`), stages it in a temp folder, backs up the
current install to `backup_v<old>/`, then applies the files after the
Python process exits (`apply_update.bat` / `apply_update.sh`) and writes
the new version to the `VERSION` file.

> **Note:** set your repository in `tools/updater.py` (`REPO`) or via the
> `SCRCPY_WIFI_REPO` env var (`owner/repo`), otherwise the check reports
> that it cannot reach the release.

### 6. Diagnostics

```cmd
START.bat check
```

Shows what is present/missing: `adb`, `scrcpy`, `cmake`, the C++ compiler,
and the **window (GUI)** block — `electron`, `node`, `npm`.

Typical problems:

- **No window, console only** — look for the `Window skipped: ...`
  line in the console, it states the exact reason. Most common: no
  `ui/node_modules` — run `cd ui` → `npm install` (requires Node.js LTS).
  Without the window everything works in the console.
- **Phone not found** — make sure the PC and the phone share one Wi-Fi
  network and "Wireless debugging" is on (Android 11+).
  `START.bat --scan` also helps.

> **About the C++ compiler (MSVC) and the VHCI driver**: only needed for the
> **experimental** "virtual USB cable" (`--experimental-usb`). Plain screen
> mirroring via scrcpy over Wi-Fi — the default — works **without them**.

### 7. Linux (Debian/Ubuntu and Arch)

Download — via git:

```bash
git clone <repository-url>
cd scrcpy-wifi-moduel
```

or without git: **Code → Download ZIP** on the repository page, unpack it,
then make the launchers executable (zip archives lose the `+x` bit):

```bash
chmod +x START.sh START_CONSOLE.sh START_UI.sh
```

One-time setup (installs Python, adb, scrcpy, cmake, C++ compiler,
Node.js, vhci tools — via `apt` on Debian/Ubuntu, via `pacman` on Arch):

```bash
bash scripts/setup_linux.sh
```

First run: enable **Settings → Developer options → Wireless debugging**
on the phone (same Wi-Fi as the PC), then:

```bash
./START.sh            # window with the phone list opens first
```

Click your phone in the window; if it is not paired yet, enter the 6-digit
code from its screen ("Pair device with pairing code"). The scrcpy window
opens automatically after connecting.

Everyday use and extras (same as Windows):

```bash
./START.sh            # list window on every launch, even for known devices
./START.sh --scan     # force-show ALL devices on the network
./START.sh --phone-ip 192.168.0.XX  # connect directly by IP
./START_CONSOLE.sh    # console only, never opens a window
./START_UI.sh         # standalone CyberDeck window
./START.sh check      # diagnostics (adb/scrcpy/cmake/compiler/GUI block)
./START.sh install    # install missing pieces (adb/scrcpy) on request
```

Notes: the C++ `agent_sender` builds with gcc via the same CMake project
(`agent_receiver` is Windows-only — on Linux mirroring goes over scrcpy TCP,
no Test Signing needed since VHCI is the in-kernel `vhci-hcd` module).

---

## 🛠️ Performance Tuning

For minimum latency and high-framerate performance:

1. **5 GHz Band**: Ensure both the PC and Android device are connected to a 5 GHz Wi-Fi network.
2. **Mobile Hotspot**: If using Windows Hotspot, configure the band to 5 GHz and disable *Power Saving* options for the host network adapter.
3. **Quality Profile**: Use `--quality low` or `--quality medium` on congested wireless networks to prevent buffer bloat.

---

## 📂 Project Structure

```text
scrcpy-wifi-module/
├── android/            # Phone app for remote mode (reverse tunnel, Kotlin, no dependencies)
├── src/                # Experimental C++ virtual USB bridge (agent_receiver / agent_sender)
├── ui/                 # CyberDeck Electron window (phone list, recent devices, quality)
├── tools/              # auto_run.py entry point + scrcpy_wifi/ package (adb, mDNS, discovery, UI backend, CLI)
├── scripts/            # Build utilities and helper scripts (setup_windows.ps1, setup_linux.sh, package_release.py)
├── .github/workflows/  # Release CI: builds Windows + Linux archives on version tags
├── tests/              # C++ unit tests (ctest) + Python tests (tests/python, unittest)
├── CMakeLists.txt      # Root CMake configuration
├── START.bat           # Launcher script for Windows (window first)
├── START_REMOTE.bat    # Remote mode (phone on another network, via the tunnel app)
├── START.sh            # Launcher script for Linux (window first)
├── START_CONSOLE.bat / START_CONSOLE.sh  # Console-only launchers
└── START_UI.bat / START_UI.sh            # Standalone CyberDeck Electron UI
```

---

## 📄 License

Distributed under the MIT License. See `LICENSE` for details.
