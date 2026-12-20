# Contributing

Thanks for wanting to help with scrcpy-wifi-module! Bug reports, ideas and pull
requests are all welcome.

## Reporting a bug

Open an issue with the **Bug report** template. The most useful things to include:

- your OS (Windows / Linux distro), phone model and Android version;
- how you connect: same Wi-Fi, remote mode via Tailscale, or USB first;
- the output of `START.bat check` (or `./START.sh check` on Linux);
- the relevant lines from the console or from `logs/`.

Please remove IP addresses, pairing codes and Tailscale names you don't want
public before posting logs.

## Suggesting a feature

Open an issue with the **Feature request** template and describe the problem you
want solved, not only the solution.

## Working on the code

The layout is described in the README under **Project Structure**. In short:

- `tools/` — the Python launcher (`auto_run.py` and the `scrcpy_wifi/` package);
- `ui/` — the Electron window (`cd ui && npm install` once);
- `src/` — the experimental C++ virtual USB bridge;
- `tests/` — C++ tests (CTest) and Python tests (`tests/python`).

### Running the checks

These are the same checks the release workflow runs:

```bash
# Python lint and tests
python -m pyflakes tools scripts/package_release.py scripts/build_installer.py
python -m unittest discover -s tests/python -v

# C++ build and tests
cmake -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build --config Release
ctest --test-dir build -C Release --output-on-failure
```

### Pull requests

1. Fork the repository and create a branch from `main`.
2. Keep each pull request to one change, and describe what it fixes or adds.
3. Add or update tests when you change behaviour in `tools/` or `src/`.
4. Make sure the checks above pass, on Windows and Linux if you can.
5. Update the README if what the user sees or runs has changed.

Write commit messages in plain English that say what changed and why.

## Code of Conduct

By taking part you agree to follow the [Code of Conduct](CODE_OF_CONDUCT.md).
