# X Post Traffic Workbench

Read README.md, then docs/MACOS-SETUP.md for a Mac deployment. Use a project-local .venv with Python 3.11+; inspect the user's actual environment first. Never assume the original developer's drive paths exist.

## Core behavior

- Default: latest 10 original top-level posts. Exclude reposts, quoted reposts and replies; sort pinned posts by their real timestamps.
- A formal average requires exactly N selected posts, with native identity and views verified for all N. Never substitute an older post because a selected post's view count is missing. Missing is not zero.
- Homepage stays account + strict average. Details and descriptive analysis are expandable.
- Keep loopback-only binding, per-launch token validation and safe text rendering. Never print tokens or ask for X login credentials.

## Setup and boundaries

- Runtime dependencies are in requirements.txt. Install them only within the user's authorized scope, using the selected .venv interpreter.
- Do not install/upgrade Python, Homebrew, browsers, OS packages or build tools without explicit permission. Do not bypass SSL verification or change system protections.
- No sudo, global pip, login items, launch agents, background schedules or deployment to external services for a local setup task.
- Existing running instances must be identified before another launch. Only operate on the exact processes started by this project/task; do not disclose unrelated process details.
- Raw post captures, results, local state, screenshots, virtual environments and binary builds are intentionally ignored. Do not force-add them.

## Checks

    .venv/bin/python -m unittest discover -s tests -v
    .venv/bin/python app.py --self-test runtime/self-test.json
    .venv/bin/python scripts/launch.py

On Windows use the equivalent .venv/Scripts/python.exe. Published unit tests use synthetic data and require no network, browser or Tk on macOS. A successful HTTP response does not prove a real scrape succeeded; record real validation separately. This repository was prepared on Windows; macOS native dialogs, browser opening and lifecycle must be checked on the receiving Mac.
