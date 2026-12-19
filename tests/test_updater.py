from pathlib import Path

import pytest

from core.brand import OWNER_ID, OWNER_NAME, brand_fingerprint, verify_brand_integrity
from core.updater import SmartUpdater, bump_semver, current_version, load_releases, pending_updates, publish_release


def test_brand_binary_integrity():
    assert OWNER_ID == 1449235608022286347
    assert OWNER_NAME == "ylemn"
    assert verify_brand_integrity() is True
    assert len(brand_fingerprint()) == 64


def test_semver_and_publish(tmp_path: Path):
    rel_file = tmp_path / "releases.json"
    with pytest.raises(ValueError, match="changelog is required"):
        publish_release([], path=rel_file)

    r1 = publish_release(["First fix"], title="Hotfix", bump="patch", path=rel_file)
    assert r1["version"] == "1.1.1"
    r2 = publish_release("New feature\nAnother line", title="Feature", bump="minor", path=rel_file)
    assert r2["version"] == "1.2.0"

    assert bump_semver("1.2.0", "major") == "2.0.0"
    loaded = load_releases(rel_file)
    assert [r["version"] for r in loaded[:2]] == ["1.2.0", "1.1.1"]


def test_sequential_smart_updater(tmp_path: Path):
    state_file = tmp_path / "state.json"
    remote = [
        {"version": "1.2.0", "files": {"hello.txt": "v1.2.0"}, "changes": ["second"]},
        {"version": "1.1.1", "files": {"hello.txt": "v1.1.1"}, "changes": ["first"]},
        {"version": "1.0.0", "files": {"hello.txt": "old"}, "changes": ["old"]},
    ]
    queue = pending_updates(remote, "1.1.0")
    assert [r["version"] for r in queue] == ["1.1.1", "1.2.0"]

    updater = SmartUpdater(root=tmp_path, state_path=state_file)
    applied = updater.apply_sequence(remote)
    assert applied == ["1.1.1", "1.2.0"]
    assert (tmp_path / "hello.txt").read_text() == "v1.2.0"
    assert current_version(state_file) == "1.2.0"
