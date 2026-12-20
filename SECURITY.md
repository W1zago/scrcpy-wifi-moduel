# Security Policy

## Supported versions

Only the latest release gets security fixes. The app can update itself from
GitHub Releases, so please update before reporting.

| Version        | Supported |
| -------------- | --------- |
| latest release | ✅        |
| older releases | ❌        |

## Reporting a vulnerability

**Please do not open a public issue for security problems.**

Report them privately through GitHub:
**Security → Report a vulnerability**
(<https://github.com/W1zago/scrcpy-wifi-moduel/security/advisories/new>).

Include what you found, how to reproduce it, and what an attacker could do with
it. You should get a reply within a week. Once a fix is released, the advisory
is published and you are credited unless you prefer not to be.

## What counts

This project handles `adb` access to phones, so issues like these are in scope:

- anything that lets another device on the network get `adb` access, pair, or
  connect without the user's approval;
- weaknesses in remote mode (tunnel, self-signed certificates, UPnP, Tailscale
  handling);
- the in-app updater downloading or running something other than an official
  release;
- secrets or pairing data leaking into logs or files readable by others.

Problems in scrcpy, adb or Tailscale themselves should go to those projects.
