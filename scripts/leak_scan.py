"""Check that nothing private is in any commit before the repo is pushed (the repo is public).

Scans every line ever added in the history, plus the commit messages. Author and committer emails are not
checked: Tom decided (10 Dec 2026) that his work email may show as the commit author. Exit 1 lists what it
found.
Usage: venv/bin/python scripts/leak_scan.py
"""
from __future__ import annotations

import re
import subprocess
import sys

PATTERNS = {
    "email address": re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+"),
    "Google Docs or Drive link": re.compile(r"docs\.google\.com|drive\.google\.com|spreadsheets/d/"),
    "Jobiqo address (belongs in the app's secrets)": re.compile(r"jobiqo\.com", re.IGNORECASE),
    "private key": re.compile(r"PRIVATE KEY|private_key_id"),
}
SELF = "scripts/leak_scan.py"
ALLOWED = ("noreply@anthropic.com", "@example.com", "@example.org", "@test", "@users.noreply.github.com")


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout


def lines() -> list[str]:
    """Every commit message, and every line ever added (this scanner's own patterns left out)."""
    messages = _git("log", "--all", "--format=%B").splitlines()
    diffs = _git("log", "--all", "-p", "--format=", "--", ".", f":(exclude){SELF}").splitlines()
    added = [line[1:] for line in diffs if line.startswith("+") and not line.startswith("+++")]
    return messages + added


def main() -> int:
    found = []
    for line in lines():
        clean = line
        for allowed in ALLOWED:
            clean = re.sub(rf"[\w.+-]*{re.escape(allowed)}\b", "", clean, flags=re.IGNORECASE)
        for what, pattern in PATTERNS.items():
            if pattern.search(clean):
                found.append(f"{what}: {line.strip()[:120]}")
    if found:
        print("Not safe to push:\n" + "\n".join(sorted(set(found))))
        return 1
    print("Leak scan clean.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
