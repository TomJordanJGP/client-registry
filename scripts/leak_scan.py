"""Check that nothing private is in any commit before the repo is pushed (the repo is public).

Scans every line ever added in the history, the commit messages, and every author and committer email
(git publishes those with each commit). Exit 1 lists what it found.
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
ALLOWED = ("noreply@anthropic.com", "@example.com", "@example.org", "@test", "@users.noreply.github.com")


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout


def lines() -> list[str]:
    """Added lines and commit messages from every commit (diff context and removed lines left out)."""
    log = _git("log", "--all", "-p", "--format=%B")
    kept = [line for line in log.splitlines() if not line.startswith(("---", "+++", "-", " ", "@@", "diff ",
                                                                       "index "))]
    return [line[1:] if line.startswith("+") else line for line in kept]   # '+@decorator' is not an email


def identities() -> list[str]:
    """The author and committer of every commit, as 'Name <email>'."""
    return _git("log", "--all", "--format=%an <%ae>%n%cn <%ce>").splitlines()


def main() -> int:
    found = []
    for line in lines() + identities():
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
