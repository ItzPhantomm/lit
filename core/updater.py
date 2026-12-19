from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

from core.brand import BASE_VERSION

RELEASES_PATH = Path("data/releases.json")
STATE_PATH = Path("data/updater_state.json")


def parse_semver(ver: str) -> tuple[int, int, int]:
    cleaned = ver.strip().lstrip("vV")
    parts = cleaned.split(".")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        raise ValueError(f"Invalid semver: {ver!r}")
    return int(parts[0]), int(parts[1]), int(parts[2])


def bump_semver(ver: str, bump: str = "patch") -> str:
    major, minor, patch = parse_semver(ver)
    kind = bump.strip().lower()
    if kind == "major":
        return f"{major + 1}.0.0"
    if kind == "minor":
        return f"{major}.{minor + 1}.0"
    if kind == "patch":
        return f"{major}.{minor}.{patch + 1}"
    raise ValueError("bump must be 'patch', 'minor', or 'major'")


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def load_releases(path: Path = RELEASES_PATH) -> list[dict[str, Any]]:
    if not path.exists():
        return [
            {
                "version": BASE_VERSION,
                "date": dt.date.today().isoformat(),
                "title": "Current Build",
                "changes": ["Initial release"],
            }
        ]
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        return []
    return sorted(data, key=lambda r: parse_semver(str(r.get("version", "0.0.0"))), reverse=True)


def current_version(state_path: Path = STATE_PATH, releases_path: Path = RELEASES_PATH) -> str:
    if state_path.exists():
        try:
            data = json.loads(state_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("version"):
                return str(data["version"])
        except Exception:
            pass
    releases = load_releases(releases_path)
    return str(releases[0]["version"]) if releases else BASE_VERSION


def save_current_version(version: str, state_path: Path = STATE_PATH) -> None:
    parse_semver(version)
    _atomic_write_json(
        state_path,
        {"version": version, "updated_at": dt.datetime.now(dt.timezone.utc).isoformat()},
    )


def publish_release(
    changelog: list[str] | str,
    *,
    title: str = "Update",
    bump: str = "patch",
    files: dict[str, str] | None = None,
    path: Path = RELEASES_PATH,
) -> dict[str, Any]:
    """Auto-increment semver from latest release and require a non-empty changelog."""
    if isinstance(changelog, str):
        changes = [line.strip().lstrip("-•* ").strip() for line in changelog.splitlines() if line.strip()]
    else:
        changes = [str(item).strip() for item in changelog if str(item).strip()]
    if not changes:
        raise ValueError("changelog is required and cannot be empty")

    existing = load_releases(path)
    latest = str(existing[0]["version"]) if existing else BASE_VERSION
    next_ver = bump_semver(latest, bump)
    entry: dict[str, Any] = {
        "version": next_ver,
        "date": dt.date.today().isoformat(),
        "title": title.strip() or f"Release {next_ver}",
        "changes": changes,
    }
    if files:
        entry["files"] = files

    existing.insert(0, entry)
    _atomic_write_json(path, existing)
    return entry


def pending_updates(
    remote_releases: list[dict[str, Any]], local_version: str
) -> list[dict[str, Any]]:
    """Return unapplied releases ordered oldest -> newest for clean sequential updates."""
    cur = parse_semver(local_version)
    newer = [r for r in remote_releases if parse_semver(str(r.get("version", "0.0.0"))) > cur]
    return sorted(newer, key=lambda r: parse_semver(str(r["version"])))


class SmartUpdater:
    """Applies queued updates sequentially (oldest -> newest) with atomic backups."""

    def __init__(self, root: Path = Path("."), state_path: Path = STATE_PATH) -> None:
        self.root = root.resolve()
        self.state_path = state_path

    def apply_sequence(
        self, remote_releases: list[dict[str, Any]], *, dry_run: bool = False
    ) -> list[str]:
        local_ver = current_version(self.state_path)
        queue = pending_updates(remote_releases, local_ver)
        applied: list[str] = []
        if not queue or dry_run:
            return [str(r["version"]) for r in queue]

        backup_dir = Path(tempfile.mkdtemp(prefix="lit-bak-"))
        try:
            for rel in queue:
                ver = str(rel["version"])
                files = rel.get("files") or {}
                if isinstance(files, dict):
                    for rel_path, content in files.items():
                        dest = (self.root / rel_path).resolve()
                        if self.root not in dest.parents:
                            raise ValueError(f"Unsafe update path rejected: {rel_path}")
                        if dest.exists():
                            bak = backup_dir / rel_path
                            bak.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(dest, bak)
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        dest.write_text(str(content), encoding="utf-8")
                save_current_version(ver, self.state_path)
                applied.append(ver)
        except Exception:
            # Roll back any modified files cleanly
            for bak_file in backup_dir.rglob("*"):
                if bak_file.is_file():
                    rel_path = bak_file.relative_to(backup_dir)
                    shutil.copy2(bak_file, self.root / rel_path)
            raise
        finally:
            shutil.rmtree(backup_dir, ignore_errors=True)

        return applied
