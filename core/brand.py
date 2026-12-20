from __future__ import annotations

import hashlib

# Binary-encoded, immutable branding constants
_OWNER_ID_BIN = b"1449235608022286347"
_OWNER_NAME_BIN = b"ylemn"
_CO_OWNER_ID_BIN = b"1259827586826244106"
_CO_OWNER_NAME_BIN = b"sufferable.ansh"
_BOT_NAME_BIN = b"lit"
_WATERMARK_BIN = b"-# made by [ylemn](https://discord.com/users/1449235608022286347)"
_PROFILE_URL_BIN = b"https://discord.com/users/1449235608022286347"
_CO_PROFILE_URL_BIN = b"https://discord.com/users/1259827586826244106"
_VERSION_BIN = b"1.5.0"

_INTEGRITY_DIGEST = hashlib.sha256(
    b"|".join(
        (
            _OWNER_ID_BIN,
            _OWNER_NAME_BIN,
            _CO_OWNER_ID_BIN,
            _CO_OWNER_NAME_BIN,
            _BOT_NAME_BIN,
            _WATERMARK_BIN,
            _PROFILE_URL_BIN,
            _CO_PROFILE_URL_BIN,
        )
    )
).hexdigest()

OWNER_ID: int = int(_OWNER_ID_BIN.decode("ascii"))
OWNER_NAME: str = _OWNER_NAME_BIN.decode("utf-8")
CO_OWNER_ID: int = int(_CO_OWNER_ID_BIN.decode("ascii"))
CO_OWNER_NAME: str = _CO_OWNER_NAME_BIN.decode("utf-8")
OWNER_IDS: tuple[int, ...] = (OWNER_ID, CO_OWNER_ID)
BOT_NAME: str = _BOT_NAME_BIN.decode("utf-8")
WATERMARK: str = _WATERMARK_BIN.decode("utf-8")
PROFILE_URL: str = _PROFILE_URL_BIN.decode("utf-8")
CO_PROFILE_URL: str = _CO_PROFILE_URL_BIN.decode("utf-8")
BASE_VERSION: str = _VERSION_BIN.decode("ascii")


def brand_fingerprint() -> str:
    payload = b"|".join(
        (
            _OWNER_ID_BIN,
            _OWNER_NAME_BIN,
            _CO_OWNER_ID_BIN,
            _CO_OWNER_NAME_BIN,
            _BOT_NAME_BIN,
            _WATERMARK_BIN,
            _PROFILE_URL_BIN,
            _CO_PROFILE_URL_BIN,
        )
    )
    return hashlib.sha256(payload).hexdigest()


def verify_brand_integrity() -> bool:
    return brand_fingerprint() == _INTEGRITY_DIGEST


def watermark_line(extra: str | None = None) -> str:
    return f"-# {extra} · made by [{OWNER_NAME}]({PROFILE_URL})" if extra else WATERMARK
