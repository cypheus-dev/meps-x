"""Configuration from environment variables (optionally a local ``.env`` file).

Secrets (the X bearer token, the xAI API key) live only in the environment, never in code, logs or the database.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

#: First day of each European Parliament term (used as default collection window start).
TERM_START = {8: "2014-07-01", 9: "2019-07-02", 10: "2024-07-16"}


class ConfigError(RuntimeError):
    """Raised when required configuration is missing or unsafe."""


def load_dotenv(path: str | os.PathLike = ".env", environ=None) -> None:
    """Tiny .env loader: KEY=VALUE lines, ``#`` comments; never overrides existing variables."""
    environ = os.environ if environ is None else environ
    p = Path(path)
    if not p.is_file():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if k and k not in environ:
            environ[k] = v


@dataclass(frozen=True)
class Settings:
    country: str = "PL"
    term: int = 10
    window_start: str = TERM_START[10]
    bearer_token: str = field(default="", repr=False)  # never printed
    x_api_base: str = "https://api.x.com/2"
    ep_api_base: str = "https://data.europarl.europa.eu/api/v2"
    data_dir: Path = Path("data")
    db_path: Path = Path("data/meps_x.db")
    delay: float = 1.2
    timeout: float = 60.0
    max_retries: int = 5
    user_agent: str = "meps-x/0.1.0 (academic research; contact: blazjus@gmail.com)"

    def require_token(self) -> str:
        if not self.bearer_token:
            raise ConfigError("No X API token. Set X_BEARER_TOKEN (see .env.example) or plug in another PostSource.")
        return self.bearer_token


def load_settings(environ=None) -> Settings:
    env = os.environ if environ is None else environ
    country = env.get("MEPSX_COUNTRY", "PL").strip().upper()
    if len(country) != 2 or not country.isalpha():
        raise ConfigError("MEPSX_COUNTRY must be an ISO 3166-1 alpha-2 code such as PL, DE or FR.")
    try:
        term = int(env.get("MEPSX_TERM", "10"))
        delay = max(0.0, float(env.get("MEPSX_REQUEST_DELAY", "1.2")))
        timeout = max(1.0, float(env.get("MEPSX_TIMEOUT", "60")))
        retries = max(1, int(env.get("MEPSX_MAX_RETRIES", "5")))
    except ValueError as exc:
        raise ConfigError(f"Invalid numeric setting: {exc}") from exc
    start = env.get("MEPSX_WINDOW_START") or TERM_START.get(term)
    if not start:
        raise ConfigError(f"Unknown term {term}: set MEPSX_WINDOW_START (YYYY-MM-DD).")
    x_base = env.get("X_API_BASE", "https://api.x.com/2").rstrip("/")
    ep_base = env.get("EP_API_BASE", "https://data.europarl.europa.eu/api/v2").rstrip("/")
    for u in (x_base, ep_base):
        if not u.lower().startswith("https://"):
            raise ConfigError("API base URLs must be https://")
    data_dir = Path(env.get("MEPSX_DATA_DIR", "data")).expanduser()
    return Settings(
        country=country,
        term=term,
        window_start=start,
        bearer_token=(env.get("X_BEARER_TOKEN") or "").strip(),
        x_api_base=x_base,
        ep_api_base=ep_base,
        data_dir=data_dir,
        db_path=Path(env.get("MEPSX_DB", str(data_dir / "meps_x.db"))).expanduser(),
        delay=delay,
        timeout=timeout,
        max_retries=retries,
        user_agent=env.get("MEPSX_USER_AGENT", Settings.user_agent),
    )
