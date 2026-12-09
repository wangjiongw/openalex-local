#!/usr/bin/env python3
"""Pre-push / release hygiene check for the public openalex-local repository.

Scans all git-tracked files and fails if any local IP address, operator username/path,
private key/credential, or forbidden local runtime/data path is present.
"""
import re
import subprocess
import sys
from pathlib import Path

FORBIDDEN_PATHS = (
    re.compile(r"^var/"),
    re.compile(r"^exports/"),
    re.compile(r"^inputs/"),
    re.compile(r"^config/local\.json$"),
    re.compile(r"^config/clickhouse(-users)?\.xml$"),
    re.compile(r"^config/manticore\.conf$"),
)

FORBIDDEN_PATTERNS = (
    ("private_ipv4_10", re.compile(r"\b10\.\d{1,3}\.\d{1,3}\.\d{1,3}\b")),
    ("private_ipv4_192", re.compile(r"\b192\.168\.\d{1,3}\.\d{1,3}\b")),
    ("private_ipv4_172", re.compile(r"\b172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}\b")),
    ("local_share_path", re.compile(r"(?<!usr)/share/[a-zA-Z0-9._-]+/")),
    ("local_home_path", re.compile(r"/(?:home|data/persist_home)/[a-zA-Z0-9._-]+/")),
    ("private_key_block", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
)

ALLOW_SELF = "scripts/check_public_hygiene.py"


def main() -> int:
    root = Path(
        subprocess.check_output(["git", "rev-parse", "--show-toplevel"], text=True).strip()
    )
    tracked = subprocess.check_output(["git", "ls-files"], cwd=root, text=True).splitlines()
    violations = []

    for rel in tracked:
        if rel == ALLOW_SELF:
            continue
        for pat in FORBIDDEN_PATHS:
            if pat.search(rel):
                violations.append(f"FORBIDDEN_PATH: {rel}")
        path = root / rel
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            for name, pat in FORBIDDEN_PATTERNS:
                if pat.search(line):
                    violations.append(f"{name}: {rel}:{lineno}: {line.strip()[:120]}")

    if violations:
        print(f"Hygiene check FAILED ({len(violations)} violation(s)):", file=sys.stderr)
        for v in violations[:50]:
            print("  -", v, file=sys.stderr)
        return 1

    print(f"Hygiene check PASSED ({len(tracked)} tracked files clean).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
