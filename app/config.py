from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv, set_key

BASE_DIR = Path(__file__).resolve().parent.parent
ENV_PATH = BASE_DIR / ".env"
DATA_DIR = BASE_DIR / "data"
IMAGES_DIR = DATA_DIR / "images"
DEBUG_DIR = DATA_DIR / "debug"
DB_PATH = DATA_DIR / "estoque.db"


@dataclass(frozen=True)
class Settings:
    portal_url: str
    portal_user: str
    portal_password: str
    portal_sistema: str
    filter_relatorio: str
    filter_referencia: str
    filter_tamanho: str
    filter_marca: str
    filter_produto: str
    refresh_interval_minutes: int
    host: str
    port: int
    playwright_channel: str
    playwright_headless: bool
    playwright_timeout_ms: int

    @property
    def has_credentials(self) -> bool:
        return bool(self.portal_user.strip() and self.portal_password.strip())

    @property
    def filter_referencias(self) -> list[str]:
        raw_parts = self.filter_referencia.replace(";", ",").split(",")
        seen: set[str] = set()
        result: list[str] = []
        for part in raw_parts:
            cleaned = " ".join(part.split()).strip()
            if not cleaned:
                continue
            key = cleaned.upper()
            if key not in seen:
                seen.add(key)
                result.append(cleaned)
        return result or ["EXTRA", "COMERCIAL"]


def _parse_bool(value: str | None, default: bool = True) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "sim", "on"}


def load_settings() -> Settings:
    """Reloads .env every time it is called so credential updates work without restart."""
    if ENV_PATH.exists():
        load_dotenv(ENV_PATH, override=True)

    return Settings(
        portal_url=os.getenv(
            "PORTAL_URL",
            "http://portal.grupoincopisos.com.br/grupo/index.php?id_cia=8",
        ).strip(),
        portal_user=os.getenv("PORTAL_USER", "").strip(),
        portal_password=os.getenv("PORTAL_PASSWORD", ""),
        portal_sistema=os.getenv("PORTAL_SISTEMA", "PED").strip() or "PED",
        filter_relatorio=os.getenv("FILTER_RELATORIO", "Estoque").strip() or "Estoque",
        filter_referencia=os.getenv("FILTER_REFERENCIA", "EXTRA,COMERCIAL").strip() or "EXTRA,COMERCIAL",
        filter_tamanho=os.getenv("FILTER_TAMANHO", "Todos").strip() or "Todos",
        filter_marca=os.getenv("FILTER_MARCA", "INCOPISOS").strip() or "INCOPISOS",
        filter_produto=os.getenv("FILTER_PRODUTO", "").strip(),
        refresh_interval_minutes=max(
            1, int(os.getenv("REFRESH_INTERVAL_MINUTES", "15") or "15")
        ),
        host=os.getenv("HOST", "127.0.0.1").strip() or "127.0.0.1",
        port=int(os.getenv("PORT", "8000") or "8000"),
        playwright_channel=os.getenv("PLAYWRIGHT_CHANNEL", "auto").strip() or "auto",
        playwright_headless=_parse_bool(os.getenv("PLAYWRIGHT_HEADLESS"), True),
        playwright_timeout_ms=max(
            5000, int(os.getenv("PLAYWRIGHT_TIMEOUT_MS", "45000") or "45000")
        ),
    )


def save_credentials(
    *,
    portal_user: str,
    portal_password: str | None = None,
    portal_sistema: str = "PED",
    env_path: Path = ENV_PATH,
) -> Settings:
    """Persists portal credentials to the local .env file and reloads settings."""
    if not env_path.exists():
        env_path.write_text("", encoding="utf-8")

    set_key(str(env_path), "PORTAL_USER", portal_user.strip(), quote_mode="always")
    if portal_password is not None and portal_password != "":
        set_key(str(env_path), "PORTAL_PASSWORD", portal_password, quote_mode="always")
    if portal_sistema.strip():
        set_key(
            str(env_path),
            "PORTAL_SISTEMA",
            portal_sistema.strip().upper(),
            quote_mode="always",
        )
    return load_settings()

