# scrcpy-wifi-module

<p align="left">
  <img src="https://img.shields.io/badge/License-MIT-yellow.svg?style=flat-square" alt="License" height="20">
  <img src="https://img.shields.io/badge/Platform-Windows_%7C_Linux-blue.svg?style=flat-square" alt="Platform" height="20">
  <img src="https://img.shields.io/badge/scrcpy-compatible-brightgreen.svg?style=flat-square" alt="Scrcpy" height="20">
</p>

> **Wireless scrcpy launcher + experimental Virtual USB-over-IP bridge**  
> Finds Android phones on the network, pairs them over Wi-Fi and starts scrcpy in one click.
> **New:** remote mode, which mirrors a phone on **any** network (mobile data too) via Tailscale.
> The virtual USB cable layer is **experimental** (see below).

> [!WARNING]
> **Virtual USB cable (C++ `agent_receiver` / `agent_sender`, VHCI) is experimental — a proof of concept.**
> It is not used for normal screen mirroring and does not work end to end yet:
> the VHCI driver integration is disabled by default (`ENABLE_VHCI=OFF`), the phone-side
> sender is a stub, URB data is not handed to the driver, and FEC/jitter handling is incomplete.
> Everything you actually use day to day — discovery, pairing, scrcpy over Wi-Fi — works **without it**.

---

## 📌 Overview

**scrcpy-wifi-module** is a launcher that removes the USB cable from [scrcpy](https://github.com/Genymobile/scrcpy).
It finds your Android phone, pairs it over Wi-Fi (Wireless debugging, Android 11+), connects `adb`
over TCP and opens scrcpy with a quality profile suited to the link. If the connection drops, it reconnects by itself.

It works in three situations:

| Where the phone is | How it connects | Command |
|---|---|---|
| Same Wi-Fi as the PC | ADB over TCP in the local network (mDNS discovery, pairing code) | `START.bat` |
| Any other network (mobile data, another Wi-Fi) | Tailscale: `adb connect 100.x.y.z:5555`, no server or router setup | `START.bat remote` |
| Any network, without Tailscale | 🧪 Tunnel app on the phone dials the PC (PC must be reachable from the internet) | `START.bat remote --tunnel-app` |
| Any network, PC behind CGNAT, no Tailscale | 🧪 Tunnel app through **your own** relay server (a small script on your VPS) | `START.bat relay add HOST:PORT KEY` |

The C++ "virtual USB cable" (`src/`) is a separate **experimental** proof of concept and is not
used for mirroring.

---

## ✨ Key Features

- ⚡ **Zero-Configuration Launcher**: Auto-detects local Android devices, handles IP lookup, and starts `scrcpy` in one step.
- 📶 **Wireless ADB Pairing (Android 11+)**: Built-in mDNS discovery for automatic pairing and instant reconnection without requiring initial USB cabling.
- 🧪 **Virtual USB Emulation (experimental)**: Proof-of-concept USB-over-IP bridge; not required and not used for normal mirroring.
- 📊 **Adaptive Streaming & Telemetry**: Dynamic network analysis (ping, jitter, loss measurement) that auto-adjusts bitrate, resolution, and frame rates for Wi-Fi hotspots or unstable networks.
- 🔄 **State Persistence**: Remembers previously paired devices for background auto-reconnect.
- 🌍 **Remote Mode via Tailscale**: Mirror a phone on mobile data or any other network. You need no server, no port forwarding, and it works behind CGNAT. The launcher finds the phone in your tailnet by itself.
- 🛰️ **Your own relay (experimental)**: Behind CGNAT the tunnel app can go through a relay server that *you* run (`tools/relay_server.py`, one file, no dependencies). There is no public server. The relay only sees encrypted bytes. Add servers in the PC window and in the phone app.
- 📲 **Tunnel App (experimental, most people do not need it)**: With Tailscale you can skip it; you need it **only if you have your own server** (relay) or a PC with a public address. A small Android app (Kotlin, no dependencies) that opens a TLS reverse tunnel to the PC, for setups without Tailscale. It is a separate release file (`scrcpy-wifi-tunnel.apk`); `remote-pair --tunnel-app` downloads it and installs it over ADB when needed, and the PC window offers to update it.
- 📦 **Installers and archives**: Each release has a Windows installer (`setup.exe`), a Linux installer (`.run`), plain archives (`.zip` / `.tar.gz`) if you'd rather unpack it yourself, and the phone app (`.apk`).
- ⬆️ **In-app updates**: The window checks GitHub Releases on start and installs a new version in one click.
- 🪟 **No console window**: On Windows the program starts hidden and writes its log to `logs\`. Only one copy runs at a time: a second click brings the open window to the front.
- 🔓 **Remote Unlock**: Wake and unlock a locked phone from the PC (PIN, password, a pattern drawn with the mouse with per-phone grid calibration, or a plain swipe; stored DPAPI-encrypted).
- ♻️ **Auto-Reconnect**: If Wi-Fi or mobile data drops mid-session, scrcpy restarts by itself once the phone is reachable again.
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

### Remote Mode (phone on another network)

Unlike the virtual USB diagrams above, this part is **implemented and in use**.
The phone and the PC are both behind NAT, so neither can accept a direct connection from the internet.
Remote mode solves this in one of two ways:

```mermaid
flowchart LR
    subgraph TS ["Default: Tailscale"]
        direction LR
        P1["Phone<br/>adbd :5555<br/>Tailscale 100.x.y.z"] <-->|"WireGuard, direct or via DERP relay"| C1["PC<br/>adb connect 100.x.y.z:5555<br/>scrcpy"]
    end
    subgraph APP ["--tunnel-app: reverse tunnel"]
        direction LR
        P2["Phone<br/>adbd :5555<br/>tunnel app"] -->|"TLS, phone dials the PC :29555"| C2["PC launcher<br/>127.0.0.1:15555<br/>adb + scrcpy"]
    end
    subgraph RL ["--tunnel-app + your own relay"]
        direction LR
        P3["Phone<br/>tunnel app"] -->|"TCP out"| R3["Your relay<br/>relay_server.py on your VPS"]
        C3["PC launcher"] -->|"TCP out"| R3
    end
```

- **Tailscale** (recommended): both devices join your private Tailscale network.
  `remote-pair` (once, over USB) enables `adb tcpip 5555` and remembers the phone's Tailscale address.
  After that, `remote` finds the phone online, connects `adb` and starts scrcpy.
- **Tunnel app**: the phone opens an outgoing TLS connection to the PC. The app pins the PC
  certificate and proves itself with a per-phone HMAC key. The launcher exposes the stream as a
  local `adb` device. The PC must be reachable on TCP `29555` (UPnP or a forwarded port).

In both modes `adb` itself still asks for its usual RSA confirmation on the phone. After a phone
reboot Android forgets `adb tcpip`, so connect the phone once and run `remote-pair` again.

---

## 🚀 Quick Start

### Prerequisites

- **Host OS**: Windows 10/11 (64-bit) or Linux (Debian/Ubuntu, Arch — see [7. Linux](#7-linux-debianubuntu-and-arch))
- **Dependencies**:
  - `Python 3.10+` (the Windows installer and `START.bat` offer to install Python 3.12 via winget)
  - `scrcpy` and `adb` available in system `PATH`
  - `Node.js LTS` (optional, only for the CyberDeck Electron window)
  - [`Tailscale`](https://tailscale.com/download) on the PC and the phone (optional, only for remote mode)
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

On Windows `START.bat` with no arguments starts the program **without a console window**
(through `START_HIDDEN.vbs`, which the installer's shortcuts use too). The log goes to
`logs\scrcpy-wifi.log`; if something fails, a message box shows where it is. To see
everything in a console instead:

```cmd
START.bat debug
```

On Linux `./START.sh` runs in the terminal. If you close the window without a choice,
the program reconnects to the last phone and continues in the console.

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
- **Phones in Tailscale** — Android phones that are online in your tailnet appear in the list too
  (marked *Tailscale*), even on another network. If the card says ADB is off, connect the phone
  once over USB and run `START.bat remote-pair`.
- **Unlock** — wakes a locked phone and unlocks it over ADB, then checks that the lock
  screen is gone. Open the ⚙ (tune) button next to it to pick how the phone unlocks:
  - **PIN** (digits) or **Password** (any text) — swipe up, type it, Enter;
  - **Pattern** — draw it with the mouse on the 3x3 grid; the PC draws it on the phone
    with `input motionevent`;
  - **No password** — just wake the screen and swipe up.

  The choice is saved in `build/unlock.json`, encrypted with Windows DPAPI (only your
  Windows account on this PC can read it; on Linux/macOS the file is `chmod 600`), and
  later the row's **Unlock** button uses it in one click. A wrong secret is forgotten at
  once so repeated clicks do not burn Android's attempts.

  **Pattern grid calibration** (for any phone): the pattern grid sits in a different place
  on every phone, and Samsung One UI hides it from `uiautomator` and screenshots. In the
  Pattern tab press **Calibrate** and tap the top-left, then the bottom-right dot on the
  phone; the PC reads the taps with `getevent` and remembers the grid for that phone.
  **Check** makes the PC tap the centre dot so you can see whether it hits (a one-dot
  pattern is not counted as a failed attempt); **Reset** goes back to the default place.
  After a phone reboot ADB is closed until the phone is unlocked by hand once.
- **Quality** — `auto` (picked from ping to the phone), `High`, `Balance`, `Speed`;
  the choice is remembered.
- Errors stay on screen with the reason and what to do
  (wrong pairing code, port closed, phone on another network, not authorized...).

#### Remote mode: phone on a different network (experimental)

Mirroring works when the phone is **not** on your Wi-Fi, for example on mobile data.
The recommended way uses **[Tailscale](https://tailscale.com/download)** (free for personal use).
The PC and the phone join your private Tailscale network, and the launcher connects to the
phone at its `100.x.y.z` address. You need no server of your own, no router settings and
no open ports, and it works behind CGNAT as well.

1. Install Tailscale on the **PC** and on the **phone**, and sign in with the **same account** on both.
2. Once, connect the phone to the PC over USB (or the same Wi-Fi) and run:
   ```bash
   START.bat remote-pair      # ./START.sh remote-pair  |  python tools/auto_run.py --tunnel-pair
   ```
   It checks Tailscale on the phone (and opens its store page if it's missing),
   remembers the phone's Tailscale address and enables `adb tcpip 5555`.
3. Every time, from any network:
   ```bash
   START.bat remote           # START_REMOTE.bat  |  ./START.sh remote  |  --tunnel
   ```
   The launcher finds the phone in Tailscale (`--pick <IP or name>` if you have several),
   runs `adb connect 100.x.y.z:5555` and starts scrcpy with a quality profile for internet links
   (capped at `medium`, override with `--quality`). If the link drops, it reconnects by itself.

- **After every phone reboot** Android forgets `adb tcpip`. Connect the phone once and
  run `remote-pair` again.
- Keep Tailscale switched on on the phone. On Android it uses the VPN slot, so it can't run
  together with another VPN.
- If no direct path through the NAT can be found, Tailscale relays the traffic through its
  DERP servers. It still works, just with a bit more latency. The launcher shows which path is used.

> **Do you need the tunnel app?** With Tailscale on both devices, no: `START.bat remote` works without it.
> You need it **only if you have your own server** (relay) or a PC with a public address.

**Alternative without Tailscale: the tunnel app (`--tunnel-app`) — experimental.** A small
Android app (`android/`) connects **to the PC** over TLS (PC certificate pinned in the app, plus a
per-phone HMAC key), and the launcher exposes it as `127.0.0.1:15555`. For this the PC must be
reachable from the internet on TCP `29555`: enable UPnP on the router, or forward the port and pass
`--tunnel-host <public IP or DDNS>`. Behind CGNAT this direct path does not work: use your own relay (below). The app is a separate release file,
`scrcpy-wifi-tunnel.apk`: `remote-pair --tunnel-app` installs it over ADB, downloading it from the
release of your version into `build/tunnel/` if needed, and again after the PC program is updated
(the newest local build in `android/app/build/outputs/apk/` is used first). You can also download the APK on the phone and install it by hand.
```bash
START.bat remote-pair --tunnel-app
START.bat remote --tunnel-app        # then tap "Connect" in the app
```
Protocol: `tools/scrcpy_wifi/tunnel.py`. Interop check of the Kotlin client against the Python
server: `python tests/python/interop_tunnel.py` (needs JDK 17 + Android SDK), and through a relay:
`python tests/python/interop_tunnel.py --relay`.

**Your own relay server (for a PC behind CGNAT).**
This project has **no public server**, and it will not get one. If the phone cannot reach your PC
directly, run a small relay on a server **you** control (any cheap VPS with a public IP). The PC and
the phone both connect *out* to it, and the relay joins them. The tunnel's TLS goes end to end
between the phone and the PC (the phone still checks the PC certificate). The relay only passes
encrypted bytes along. It cannot see the screen, the keys or adb.

1. On the server (Python 3.8+, no dependencies, copy just this one file):
   ```bash
   python3 relay_server.py --port 29556 --key MyLongPassword
   ```
   Open TCP `29556` in the server's firewall. To keep it running, use a systemd unit like this one:
   ```ini
   # /etc/systemd/system/scrcpy-relay.service
   [Service]
   ExecStart=/usr/bin/python3 /opt/scrcpy-relay/relay_server.py --port 29556 --key MyLongPassword
   Restart=always
   DynamicUser=yes
   [Install]
   WantedBy=multi-user.target
   ```
2. Add it on the PC: in the window open **Your own servers (relay)** and enter `host:29556` and the
   password, or run `START.bat relay add my-vps.example.com:29556 MyLongPassword`
   (`START.bat relay` lists and checks them, `START.bat relay remove HOST:PORT` deletes one).
3. Add it on the phone: run `remote-pair --tunnel-app` again (the pairing link carries the list),
   or type the same address and password in the app under **Your own servers (relay)**.
4. `START.bat remote --tunnel-app` as usual. The phone tries the PC directly first, then your relays.

Without `--key` anyone who knows the address can use your relay to pass traffic (but cannot get
into your phone or PC), so set a password. The key travels in plain text to the relay, so pick one
you use nowhere else. Relay protocol: `tools/relay_server.py` (server), `tools/scrcpy_wifi/relay.py`
(PC side).

---

## ⬇️ Download & Usage

### 1. Download

Get the latest version from the **[Releases page](https://github.com/W1zago/scrcpy-wifi-moduel/releases/latest)**:

| File | What it is |
|---|---|
| `scrcpy-wifi-module-win64-setup.exe` | **Windows installer** (recommended). Installs for the current user (no admin rights), into `%LOCALAPPDATA%\Programs\scrcpy-wifi-module`, adds Start menu (and optionally desktop) shortcuts, and offers to install Python if it is missing |
| `scrcpy-wifi-module-win64.zip` | Windows archive: unpack anywhere and run `START.bat` |
| `scrcpy-wifi-module-linux-installer.run` | **Linux installer**: `sh scrcpy-wifi-module-linux-installer.run` (see [7. Linux](#7-linux-debianubuntu-and-arch)) |
| `scrcpy-wifi-module-linux.tar.gz` | Linux archive: unpack anywhere and run `./START.sh` |
| `scrcpy-wifi-tunnel.apk` | 🧪 Phone app for remote mode without Tailscale (`--tunnel-app`). **Needed only if you have your own server (relay) or a PC with a public address.** Optional: `remote-pair --tunnel-app` installs it for you |

Every option is the same program: the installers only unpack it, add shortcuts and an uninstaller.
The in-app updater works for all of them.

From source — via git:

```cmd
git clone https://github.com/W1zago/scrcpy-wifi-moduel.git
cd scrcpy-wifi-moduel
```

### 2. What to install

| Program | Why | How to install |
|---|---|---|
| Python 3.10+ | Runs `START.bat` | The Windows installer offers it (winget). Or from [python.org](https://www.python.org/downloads/): during setup keep **Add python.exe to PATH** checked |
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
3. Launch it: the **scrcpy-wifi-module** shortcut (after the installer), or double-click:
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

Phone on another network (remote mode, see [Remote mode](#remote-mode-phone-on-a-different-network-experimental)):

```cmd
START.bat remote-pair             :: once, phone on USB: prepares it for remote access
START_REMOTE.bat                  :: every time: finds the phone via Tailscale, opens scrcpy
START.bat remote --pick NAME      :: several phones in Tailscale: choose one by IP or name
```

### 5. Updating

No need to delete the folder and re-download the ZIP from GitHub.

**From the app window:** on start the window asks GitHub once whether a newer
version exists (it downloads nothing by itself). If there is one, the version
chip in the title bar lights up and a banner offers **Update**: the app
downloads it, closes, installs and opens again. Click the version chip to check
by hand. In a git checkout the window only suggests `git pull`.

Installed with `setup.exe` or the `.run` installer? The same updater works there too,
or simply run the newer installer over the old install: your paired phones and
settings (`build/`) are kept.

**Phone app (remote mode):** if a phone connected over ADB has an older
`scrcpy-wifi tunnel` app, the window offers to update it — installed over ADB,
nothing to tap on the phone. The app on the phone also checks for updates
itself (card at the top; tap the version in the footer to check again).

Or run the updater from the console:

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
(`win64.zip` / `linux.tar.gz`), stages it in a temp folder, and after the
Python process exits a script (`apply_update.bat` / `apply_update.sh`) backs up
the program to `backup_v<old>/`, copies the new files, removes the ones the new
version no longer has and writes the `VERSION` file last. If some files cannot
be replaced, it restores the old version and says so (details in
`logs/update.log`). Your data in `build/` and `logs/` is not touched.

**For maintainers — signing the phone app.** Android installs an update only
if it is signed with the same key as the installed app. Run once:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup_android_signing.ps1
```

It creates the key in `%USERPROFILE%\.scrcpy-wifi\signing\`, writes
`android\keystore.properties` (git-ignored) and, with your confirmation, uploads
it as GitHub Actions secrets. **Back up both files.** The APK version comes from
`VERSION` (the release tag must match it). Phones with an app built before the
fixed key need one uninstall + install (pairing is redone once). The release
workflow builds the APK, runs its unit tests and attaches it to the release.

**For maintainers — making a release.** Set the new version in `VERSION`
(and `ui/package.json`), commit, then push a matching tag:

```bash
git tag v1.2.3
git push origin v1.2.3
```

`.github/workflows/release.yml` runs the C++ and Python tests on Windows and Linux,
builds both archives and both installers and publishes the GitHub Release.
To build the packages locally: `python scripts/build_installer.py --platform win`
(needs [Inno Setup 6](https://jrsoftware.org/isinfo.php)) or `--platform linux`.

> **Note:** the updater reads releases from `W1zago/scrcpy-wifi-moduel`
> (`REPO` in `tools/updater.py`). For a fork set the `SCRCPY_WIFI_REPO`
> env var (`owner/repo`).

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
- **PC and phone on the same Wi-Fi but they can't see each other** — the router
  isolates clients (AP isolation / guest network, often Wi-Fi vs. cable). Turn the isolation
  off in the router, or use remote mode via Tailscale, which doesn't care about it.
- **Remote mode: "Tailscale on this PC is not signed in / not running"** — open
  Tailscale from the tray and sign in, using the same account as on the phone.
- **Remote mode: phone is online, but `adb connect` fails** — the phone was rebooted and forgot
  `adb tcpip`. Connect it over USB and run `START.bat remote-pair`. If the phone asks
  "Allow USB debugging?", allow it.
- **Remote mode is slow** — the launcher prints whether Tailscale goes `direct` or through a
  `relay`. A relay adds latency. Try `--quality low`.

> **About the C++ compiler (MSVC) and the VHCI driver**: only needed for the
> **experimental** "virtual USB cable" (`--experimental-usb`). Plain screen
> mirroring via scrcpy over Wi-Fi — the default — works **without them**.

### 7. Linux (Debian/Ubuntu and Arch)

**Installer (recommended).** Download `scrcpy-wifi-module-linux-installer.run` from the
[Releases page](https://github.com/W1zago/scrcpy-wifi-moduel/releases/latest) and run it
(no `sudo` needed for the program itself):

```bash
sh scrcpy-wifi-module-linux-installer.run
```

It installs into `~/.local/share/scrcpy-wifi-module`, adds a `scrcpy-wifi` command to
`~/.local/bin`, a menu entry, and offers to run the dependency setup below (that part
uses `sudo`). Options: `--dir DIR` (another folder), `--yes` (no questions),
`--no-deps` (skip the dependency setup). To remove it: `sh ~/.local/share/scrcpy-wifi-module/uninstall.sh`.

**Archive.** Or unpack `scrcpy-wifi-module-linux.tar.gz` anywhere, or clone the repository:

```bash
git clone https://github.com/W1zago/scrcpy-wifi-moduel.git
cd scrcpy-wifi-moduel
```

(**Code → Download ZIP** works too, but zip archives lose the `+x` bit:
`chmod +x START.sh START_CONSOLE.sh START_UI.sh`.)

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
4. **Remote mode**: over the internet the phone's upload speed is the bottleneck, so the launcher caps
   quality at `medium` (1280 px, 6 Mbit/s, 30 fps). About 2–3 GB per hour of mirroring. On mobile data
   with a weak signal use `--quality low`.

---

## 📂 Project Structure

```text
scrcpy-wifi-module/
├── android/            # Phone app for remote mode without Tailscale (reverse tunnel, Kotlin) (release file scrcpy-wifi-tunnel.apk)
├── src/                # Experimental C++ virtual USB bridge (agent_receiver / agent_sender)
├── ui/                 # CyberDeck Electron window (phone list, recent devices, quality)
├── tools/              # auto_run.py entry point + scrcpy_wifi/ package (adb, mDNS, discovery, UI backend, CLI,
│                       #   unlock.py, hidden.py, remote mode: remote.py, tailscale.py, tunnel.py, upnp.py,
│                       #   selfcert.py, relay.py) + updater.py (in-app updates from GitHub Releases)
│                       #   + relay_server.py (your own relay for remote mode, runs on your VPS)
├── scripts/            # Setup and release scripts (setup_windows.ps1, setup_linux.sh, package_release.py, build_installer.py)
├── installer/          # Installer sources: Inno Setup script (Windows) and the self-extracting .run header (Linux)
├── .github/workflows/  # Release CI on version tags: tests, Windows + Linux archives and installers
├── tests/              # C++ unit tests (ctest) + Python tests (tests/python, unittest; tunnel/Tailscale in test_tunnel.py)
├── CMakeLists.txt      # Root CMake configuration
├── START.bat           # Launcher script for Windows (window first)
├── START_HIDDEN.vbs    # Windows launcher without a console window (log in logs\), used by the shortcuts
├── START_REMOTE.bat    # Remote mode (phone on another network, via Tailscale or the tunnel app)
├── START.sh            # Launcher script for Linux (window first)
├── START_CONSOLE.bat / START_CONSOLE.sh  # Console-only launchers
└── START_UI.bat / START_UI.sh            # Standalone CyberDeck Electron UI
```

---

## 📄 License

Distributed under the MIT License. See `LICENSE` for details.
