## What does this change?

<!-- A short description of the change and why it's needed. -->

Fixes #<!-- issue number, if any -->

## How was it tested?

<!-- Which OS, phone, connection mode; which commands you ran. -->

## Checklist

- [ ] Python tests pass: `python -m unittest discover -s tests/python`
- [ ] Lint passes: `python -m pyflakes tools scripts/package_release.py scripts/build_installer.py`
- [ ] C++ tests pass (if `src/` changed): `ctest --test-dir build -C Release`
- [ ] README updated if what the user sees or runs has changed
