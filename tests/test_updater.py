from pathlib import Path

import pytest

from core.brand import (
    BASE_VERSION,
    CO_OWNER_ID,
    OWNER_ID,
    OWNER_IDS,
    OWNER_NAME,
    brand_fingerprint,
    verify_brand_integrity,
)
from core.updater import (
    SmartUpdater,
    bump_semver,
    current_version,
    load_releases,
    pending_updates,
    publish_release,
    save_current_version,
)


def test_brand_binary_integrity():
    assert OWNER_ID == 1449235608022286347
    assert CO_OWNER_ID == 1259827586826244106
    assert OWNER_IDS == (1449235608022286347, 1259827586826244106)
    assert OWNER_NAME == "ylemn"
    assert verify_brand_integrity() is True
    assert len(brand_fingerprint()) == 64


def test_semver_and_publish(tmp_path: Path):
    rel_file = tmp_path / "releases.json"
    with pytest.raises(ValueError, match="changelog is required"):
        publish_release([], path=rel_file)

    exp1 = bump_semver(BASE_VERSION, "patch")
    exp2 = bump_semver(exp1, "minor")
    r1 = publish_release(["First fix"], title="Hotfix", bump="patch", path=rel_file)
    assert r1["version"] == exp1
    r2 = publish_release("New feature\nAnother line", title="Feature", bump="minor", path=rel_file)
    assert r2["version"] == exp2

    assert bump_semver("1.2.0", "major") == "2.0.0"
    loaded = load_releases(rel_file)
    assert [r["version"] for r in loaded[:2]] == [exp2, exp1]


def test_sequential_smart_updater(tmp_path: Path):
    state_file = tmp_path / "state.json"
    save_current_version("1.1.0", state_file)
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


def test_secret_encryption_roundtrip(monkeypatch: pytest.MonkeyPatch):
    from core.crypto_store import decrypt_secret, encrypt_secret, mask_token

    monkeypatch.setenv("TOKEN_SECRET", "unit-test-secret-key")
    sample = "mfa.example_secret_token_value_1234"
    enc = encrypt_secret(sample)
    assert sample not in enc
    assert decrypt_secret(enc) == sample
    assert mask_token(sample) == "mfa.••••••…1234"
