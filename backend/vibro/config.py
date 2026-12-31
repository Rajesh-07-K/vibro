from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="VIBRO_", env_file=ROOT / ".env", extra="ignore")

    database_url: SecretStr
    test_database_url: SecretStr | None = None
    ee_project: str = "vibro-ai"
    evidence_dir: Path | None = None
    pseudonym_secret: SecretStr | None = None
    api_key_hashes: dict[str, str] = {}
    allow_synthetic: bool = False
    cors_origins: list[str] = ["http://localhost:5173"]

    @field_validator("evidence_dir", mode="before")
    @classmethod
    def _blank_is_none(cls, v):
        return v or None

    @field_validator("evidence_dir")
    @classmethod
    def _outside_repo(cls, v: Path | None):
        if v is not None and v.resolve().is_relative_to(ROOT):
            raise ValueError("VIBRO_EVIDENCE_DIR must be outside the repository")
        return v


@lru_cache
def get_settings() -> Settings:
    return Settings()
