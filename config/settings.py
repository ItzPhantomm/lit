from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True, slots=True)
class Config:
    discord_token: str
    ai_base_url: str
    ai_api_key: str
    ai_chat_model: str
    ai_image_model: str
    db_path: Path
    log_level: str
    update_api_url: str = "https://lit-api.notforyo5.workers.dev"
    update_api_host: str = "127.0.0.1"
    update_api_port: int = 8787
    update_api_key: str = ""

    @classmethod
    def from_env(cls, env_path: Path | None = None) -> Config:
        load_dotenv(dotenv_path=env_path)
        token = os.getenv("DISCORD_TOKEN", "").strip()
        if not token:
            raise RuntimeError("DISCORD_TOKEN is required in environment or .env")

        return cls(
            discord_token=token,
            ai_base_url=os.getenv("AI_BASE_URL", "https://api.openai.com/v1").rstrip("/"),
            ai_api_key=os.getenv("AI_API_KEY", "").strip(),
            ai_chat_model=os.getenv("AI_CHAT_MODEL", "gpt-4o-mini").strip(),
            ai_image_model=os.getenv("AI_IMAGE_MODEL", "dall-e-3").strip(),
            db_path=Path(os.getenv("DB_PATH", "data/lit.db")),
            log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
            update_api_url=os.getenv("UPDATE_API_URL", "https://lit-api.notforyo5.workers.dev").rstrip("/"),
            update_api_host=os.getenv("UPDATE_API_HOST", "127.0.0.1").strip(),
            update_api_port=int(os.getenv("UPDATE_API_PORT", "8787")),
            update_api_key=os.getenv("UPDATE_API_KEY", "").strip(),
        )
