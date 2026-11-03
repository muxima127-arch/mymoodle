"""URL e pasta de destino em JSON (sem segredos); o token vive no Keychain."""

from __future__ import annotations

import json
import os
from pathlib import Path

import keyring
from keyring.errors import KeyringError

from .errors import MoodleError

SERVICE = "mymoodle"
CONFIG_PATH = Path(os.environ.get("MYMOODLE_CONFIG", Path.home() / ".config" / "mymoodle" / "config.json"))
DEFAULT_DEST = Path.home() / "Documents" / "Faculdade-Moodle"


def normalize_url(url: str) -> str:
    url = url.strip().rstrip("/")
    if not url.startswith("https://"):
        if url.startswith("http://"):
            raise MoodleError("Usa https:// (o token não deve viajar em http).")
        url = "https://" + url
    return url


def load() -> dict:
    try:
        return json.loads(CONFIG_PATH.read_text())
    except FileNotFoundError:
        return {}
    except json.JSONDecodeError as e:
        raise MoodleError(f"Config corrompida em {CONFIG_PATH}: {e}") from e


def save(data: dict) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(data, indent=2, ensure_ascii=False))
    CONFIG_PATH.chmod(0o600)


def store_token(url: str, token: str) -> None:
    try:
        keyring.set_password(SERVICE, url, token)
    except KeyringError as e:
        raise MoodleError(
            f"Não consegui guardar o token no Keychain ({e}). "
            "Em alternativa define MYMOODLE_TOKEN no ambiente."
        ) from e


def get_token(url: str) -> str | None:
    env = os.environ.get("MYMOODLE_TOKEN")
    if env:
        return env
    try:
        return keyring.get_password(SERVICE, url)
    except KeyringError:
        return None


def delete_token(url: str) -> None:
    try:
        keyring.delete_password(SERVICE, url)
    except KeyringError:
        pass


def require_login() -> tuple[str, str]:
    cfg = load()
    url = os.environ.get("MYMOODLE_URL") or cfg.get("url")
    if not url:
        raise MoodleError("Ainda não fizeste login. Corre `mymoodle auth login`.")
    token = get_token(url)
    if not token:
        raise MoodleError("Não encontrei token. Corre `mymoodle auth login`.")
    return url, token


def dest_dir() -> Path:
    return Path(load().get("dest") or DEFAULT_DEST).expanduser()
