#!/usr/bin/env python3
"""Print the package version tag and, if asked, write its changelog section.

Used by .github/workflows/release.yml. The workflow creates the git tag and GitHub
release with ``gh``; this file only reads pyproject.toml and CHANGELOG.md.
Set RELEASE_NOTES_PATH to write the notes for that tag.
"""

from __future__ import annotations

import os
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]


def package_version(root: pathlib.Path = ROOT) -> str:
    text = (root / "pyproject.toml").read_text(encoding="utf-8")
    match = re.search(r'(?m)^version = "(.+)"', text)
    if not match:
        raise SystemExit("version not found in pyproject.toml")
    return match.group(1)


def notes_for(version: str, root: pathlib.Path = ROOT) -> str:
    text = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    marker = f"## [{version}]"
    start = text.find(marker)
    if start < 0:
        return f"Release {version}.\n"
    rest = text[start + len(marker) :]
    nxt = rest.find("\n## ")
    body = rest if nxt < 0 else rest[:nxt]
    return f"## [{version}]{body}".strip() + "\n"


def main() -> int:
    version = package_version()
    path = os.environ.get("RELEASE_NOTES_PATH", "").strip()
    if path:
        pathlib.Path(path).write_text(notes_for(version), encoding="utf-8")
    print(f"v{version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
