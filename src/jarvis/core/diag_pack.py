"""Local-only diagnostics bundle packager (/diag pack): safe SQLite backup, logs, and redacted config."""

from __future__ import annotations

import datetime
import platform
import sqlite3
import subprocess
import tempfile
import zipfile
from pathlib import Path

_SECRET_EXACT_KEYS = frozenset(
    {"api_key", "apikey", "key", "token", "secret", "password", "auth_token"}
)
_SECRET_SUFFIXES = ("_key", "_token", "_secret", "_password")
_MAX_LOG_TAIL_BYTES = 204800


def redact_config_text(text: str) -> str:
    """Redact secret-like YAML key values while preserving indentation, comments, and normal keys."""
    out: list[str] = []
    for line in (text or "").splitlines(keepends=True):
        body = line.rstrip("\r\n")
        eol = line[len(body) :]
        stripped = body.lstrip()
        if not stripped or stripped.startswith("#") or ":" not in body:
            out.append(line)
            continue
        key_part, val_part = body.split(":", 1)
        k = key_part.strip().strip("\"'").lower()
        is_secret = k in _SECRET_EXACT_KEYS or k.endswith(_SECRET_SUFFIXES)
        val_clean = val_part.strip()
        if is_secret and val_clean and not val_clean.startswith("#"):
            indent = body[: len(body) - len(stripped)]
            out.append(f"{indent}{key_part.strip()}: ***{eol}")
        else:
            out.append(line)
    return "".join(out)


def _git_short_head(project_root: Path) -> str:
    try:
        res = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(project_root),
            capture_output=True,
            text=True,
            timeout=10,
        )
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip()
    except Exception:
        pass
    return "unknown"


def _unique_zip_path(out_dir: Path, base_name: str) -> Path:
    candidate = out_dir / f"{base_name}.zip"
    if not candidate.exists():
        return candidate
    idx = 1
    while True:
        cand = out_dir / f"{base_name}_{idx}.zip"
        if not cand.exists():
            return cand
        idx += 1


def build_diagnostics_zip(project_root: Path, out_dir: Path | None = None) -> Path:
    """Build a local diagnostics zip without modifying originals or performing any network calls."""
    root = Path(project_root)
    target_dir = Path(out_dir) if out_dir is not None else (root / "data" / "diagnostics")
    target_dir.mkdir(parents=True, exist_ok=True)

    now = datetime.datetime.now().astimezone()
    base_name = f"diag_{now.strftime('%Y%m%d_%H%M%S')}"
    zpath = _unique_zip_path(target_dir, base_name)

    with zipfile.ZipFile(zpath, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        # 1. Safe SQLite WAL backup via sqlite3.Connection.backup
        db_path = root / "data" / "jarvis.db"
        if db_path.is_file():
            with tempfile.TemporaryDirectory(prefix="jarvis_diag_db_") as tmpdir:
                tmp_db = Path(tmpdir) / "jarvis.db"
                src_conn = sqlite3.connect(str(db_path), timeout=5.0)
                dst_conn = sqlite3.connect(str(tmp_db))
                try:
                    src_conn.backup(dst_conn)
                finally:
                    dst_conn.close()
                    src_conn.close()
                zf.write(tmp_db, arcname="data/jarvis.db")

        # 2. Recent 3 GUI step logs
        gui_logs_dir = root / "data" / "gui_logs"
        if gui_logs_dir.is_dir():
            step_files = [p for p in gui_logs_dir.glob("*/steps.jsonl") if p.is_file()]
            step_files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            for sp in step_files[:3]:
                zf.writestr(f"data/gui_logs/{sp.parent.name}/steps.jsonl", sp.read_bytes())

        # 3. Recent 2 runtime logs (tail <= 200KB each)
        logs_dir = root / "data" / "logs"
        if logs_dir.is_dir():
            log_files = [
                p
                for p in logs_dir.iterdir()
                if p.is_file() and p.suffix.lower() in (".log", ".txt")
            ]
            log_files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            for lp in log_files[:2]:
                size = lp.stat().st_size
                with lp.open("rb") as fh:
                    if size > _MAX_LOG_TAIL_BYTES:
                        fh.seek(size - _MAX_LOG_TAIL_BYTES)
                    tail_bytes = fh.read()
                safe_text = tail_bytes.decode("utf-8", errors="replace")
                zf.writestr(f"data/logs/{lp.name}", safe_text.encode("utf-8"))

        # 4. Redacted config copy
        cfg_path = root / "config" / "default_config.yaml"
        if cfg_path.is_file():
            raw_cfg = cfg_path.read_text(encoding="utf-8", errors="replace")
            redacted = redact_config_text(raw_cfg)
            zf.writestr("config/default_config.yaml", redacted.encode("utf-8"))

        # 5. Build & runtime environment info
        info_lines = [
            f"git_head: {_git_short_head(root)}",
            f"python_version: {platform.python_version()}",
            f"packed_at: {now.isoformat()}",
        ]
        zf.writestr("build_info.txt", ("\n".join(info_lines) + "\n").encode("utf-8"))

    return zpath
