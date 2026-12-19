@echo off
REM START_REMOTE.bat - phone on ANY network (mobile data) via Tailscale (or --tunnel-app).
REM Prepare once first: START.bat remote-pair (phone connected over USB or the same Wi-Fi).
REM NOTE: keep this file pure ASCII + CRLF, otherwise cmd.exe breaks.
call "%~dp0START.bat" remote %*
