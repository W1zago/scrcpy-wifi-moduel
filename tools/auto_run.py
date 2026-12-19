#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
auto_run.py — одна команда: знайти телефон у Wi-Fi і відкрити scrcpy.

    python tools/auto_run.py                    вікно зі списком телефонів -> scrcpy
    python tools/auto_run.py --phone-ip IP      одразу на вказаний телефон
    python tools/auto_run.py --check            діагностика (adb, scrcpy, вікно)
    python tools/auto_run.py --electron-mode    бекенд для вікна (запускає Electron)
    python tools/auto_run.py --experimental-usb ЕКСПЕРИМЕНТАЛЬНО: C++ віртуальний USB
    python tools/auto_run.py --mode demo        ЕКСПЕРИМЕНТАЛЬНО: віртуальний USB без телефону
    python tools/auto_run.py --hidden           без консолі, лог у logs/ (START_HIDDEN.vbs)

Код — у пакеті tools/scrcpy_wifi/ (adb, mdns, discovery, ui_backend, cli, ...).
Повний список прапорців: --help.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from scrcpy_wifi.cli import main  # noqa: E402

if __name__ == "__main__":
    if "--hidden" in sys.argv[1:]:
        sys.argv.remove("--hidden")
        from scrcpy_wifi.hidden import run_hidden  # noqa: E402
        sys.exit(run_hidden(main))
    sys.exit(main())
