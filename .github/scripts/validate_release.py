"""Validate a release version and write its CHANGELOG.md notes to the given file."""

from __future__ import annotations

import json
import re
import sys
import tomllib
from pathlib import Path


def main(version: str, notes_path: str) -> None:
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise SystemExit(
            "Release tags must be the exact SemVer version from CHANGELOG.md (for example 0.6.2)."
        )

    changelog = Path("CHANGELOG.md").read_text(encoding="utf-8")
    headings = list(
        re.finditer(r"^## \[(\d+\.\d+\.\d+)\](?:\s+-\s+.*)?$", changelog, re.MULTILINE)
    )
    if not headings or headings[0].group(1) != version:
        current = headings[0].group(1) if headings else "none"
        raise SystemExit(
            f"Tag {version} must match the newest released CHANGELOG.md version ({current})."
        )

    frontend_version = json.loads(Path("frontend/package.json").read_text(encoding="utf-8"))[
        "version"
    ]
    backend_version = tomllib.loads(Path("backend/pyproject.toml").read_text(encoding="utf-8"))[
        "project"
    ]["version"]
    if frontend_version != version or backend_version != version:
        raise SystemExit(
            "Release version must also match frontend/package.json and backend/pyproject.toml."
        )

    start = headings[0].end()
    next_heading = re.search(r"^## \[", changelog[start:], re.MULTILINE)
    end = start + next_heading.start() if next_heading else len(changelog)
    notes = changelog[start:end].strip()
    if not notes:
        raise SystemExit("The matching CHANGELOG.md release section must contain release notes.")
    Path(notes_path).write_text(notes + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
