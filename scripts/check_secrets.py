"""Git pre-commit and repository secret scanner for J.A.R.V.I.S."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("Keenable API Key", re.compile(r"keen_[a-zA-Z0-9]{6,}_[a-fA-F0-9]{16,}")),
    ("OpenAI / DeepSeek Key", re.compile(r"\bsk-[a-zA-Z0-9_-]{20,}\b")),
    ("GitHub Token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}\b")),
    ("Google API Key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("AWS Access Key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
]

IGNORE_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".ico", ".mp3", ".wav", ".db", ".sqlite", ".pdf", ".docx"}


def scan_text(text: str, label: str = "<input>") -> list[str]:
    findings: list[str] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        for name, pat in SECRET_PATTERNS:
            if pat.search(line):
                findings.append(f"{label}:{line_no} matched {name}")
    return findings


def _git_output(args: list[str]) -> str:
    proc = subprocess.run(["git", *args], capture_output=True, text=True, encoding="utf-8", errors="ignore", check=False)
    return proc.stdout if proc.returncode == 0 else ""


def scan_staged() -> list[str]:
    findings: list[str] = []
    names = [n.strip() for n in _git_output(["diff", "--cached", "--name-only"]).splitlines() if n.strip()]
    for name in names:
        if Path(name).name == ".env" or (Path(name).name.startswith(".env.") and Path(name).name != ".env.example"):
            findings.append(f"{name}: staged .env file is forbidden")
    diff = _git_output(["diff", "--cached", "-U0"])
    current_file = "<staged>"
    for line in diff.splitlines():
        if line.startswith("+++ b/"):
            current_file = line[6:].strip()
        elif line.startswith("+") and not line.startswith("+++"):
            findings.extend(scan_text(line[1:], current_file))
    return findings


def scan_all_tracked(root: Path) -> list[str]:
    findings: list[str] = []
    names = [n.strip() for n in _git_output(["ls-files"]).splitlines() if n.strip()]
    if not names:
        for p in root.rglob("*"):
            if not p.is_file():
                continue
            rel = p.relative_to(root)
            if any(part in {".git", ".venv", "__pycache__", "data"} for part in rel.parts):
                continue
            if p.name == ".env" or p.suffix.lower() in IGNORE_SUFFIXES:
                continue
            try:
                findings.extend(scan_text(p.read_text(encoding="utf-8"), str(rel)))
            except Exception:
                continue
        return findings

    for name in names:
        p = root / name
        if not p.is_file() or p.suffix.lower() in IGNORE_SUFFIXES:
            continue
        if p.name == ".env":
            findings.append(f"{name}: tracked .env file is forbidden")
            continue
        try:
            findings.extend(scan_text(p.read_text(encoding="utf-8"), name))
        except Exception:
            continue
    return findings


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    root = Path(__file__).resolve().parents[1]
    findings = scan_all_tracked(root) if "--all" in args else scan_staged()
    if findings:
        print("[SECRET GUARD] Commit blocked! Potential secrets detected:", file=sys.stderr)
        for item in findings:
            print(f"  - {item}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
