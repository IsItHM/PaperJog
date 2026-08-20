"""Shared utilities: config loading + a resilient HTTP getter with backoff.

Config resolution order (first hit wins):
  1. $PAPERSCRAPER_CONFIG environment variable
  2. --config CLI flag (set via set_config_path before load_config is called)
  3. ./config.yaml in the current working directory
  4. configs/example_flood.yaml shipped with the package (last-resort default)

The HTTP layer retries transient failures (429/5xx/timeouts) with exponential
backoff, because public scholarly APIs (OpenAlex especially) rate-limit hard.
"""
from __future__ import annotations
import os
import time
from pathlib import Path
from functools import lru_cache

import httpx
import yaml
from tenacity import (
    retry, stop_after_attempt, wait_exponential, retry_if_exception_type,
)

_PKG_DIR = Path(__file__).resolve().parent
_REPO_DIR = _PKG_DIR.parent
_DEFAULT_CONFIG = _REPO_DIR / "configs" / "example_flood.yaml"

# Overridable at runtime (e.g. from the CLI) before the first load_config call.
_CONFIG_PATH_OVERRIDE: Path | None = None


def set_config_path(path: str | os.PathLike) -> None:
    """Force a specific config file (used by the CLI --config flag)."""
    global _CONFIG_PATH_OVERRIDE
    _CONFIG_PATH_OVERRIDE = Path(path).resolve()
    load_config.cache_clear()


def resolve_config_path() -> Path:
    if _CONFIG_PATH_OVERRIDE is not None:
        return _CONFIG_PATH_OVERRIDE
    env = os.environ.get("PAPERSCRAPER_CONFIG")
    if env:
        return Path(env).resolve()
    cwd_cfg = Path.cwd() / "config.yaml"
    if cwd_cfg.exists():
        return cwd_cfg
    return _DEFAULT_CONFIG


def _resolve_path(value: str, base: Path) -> str:
    """Resolve a config-relative path against the config file's directory.

    Absolute paths pass through; relative paths are anchored to the config dir
    so a config can be moved without rewriting every path.
    """
    p = Path(value)
    if p.is_absolute():
        return str(p)
    return str((base / p).resolve())


@lru_cache(maxsize=1)
def load_config() -> dict:
    path = resolve_config_path()
    with open(path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    base = path.parent
    # Resolve well-known path fields relative to the config file location so the
    # repo is portable (no absolute paths baked into the config are required).
    q = cfg.get("quartile", {})
    if q.get("scimago_csv"):
        q["scimago_csv"] = _resolve_path(q["scimago_csv"], base)
    mem = cfg.get("memory", {})
    for k in ("db", "bibliography_md", "events_jsonl"):
        if mem.get(k):
            mem[k] = _resolve_path(mem[k], base)
    return cfg


class RetryableHTTP(Exception):
    """Raised for transient HTTP failures (429/5xx/timeouts) to trigger retry."""


def _user_agent() -> str:
    cfg = load_config()
    name = cfg.get("project", {}).get("name", "PaperScraper")
    email = cfg.get("contact_email", "unknown@example.com")
    return f"{name} (mailto:{email})"


def _mk_client(timeout: float | None = None, extra_headers: dict | None = None) -> httpx.Client:
    cfg = load_config()
    headers = {"User-Agent": _user_agent()}
    if extra_headers:
        headers.update(extra_headers)
    return httpx.Client(
        timeout=timeout or cfg["http"]["timeout_seconds"],
        follow_redirects=True,
        headers=headers,
    )


def get_json(
    url: str,
    params: dict | None = None,
    *,
    timeout: float | None = None,
    max_retries: int | None = None,
    headers: dict | None = None,
    retry_on_429: bool = True,
) -> dict | None:
    """GET a URL and return parsed JSON, retrying transient errors.

    Returns None on permanent failure (e.g. 404) rather than raising, so a
    single bad query never crashes a batch run. `retry_on_429=False` treats
    HTTP 429 as permanent (returns None immediately) for sources under a hard
    quota wall where backing off cannot help this run.
    """
    cfg = load_config()
    http = cfg["http"]
    attempts = max_retries or http["max_retries"]

    @retry(
        retry=retry_if_exception_type((RetryableHTTP, httpx.TransportError)),
        wait=wait_exponential(
            multiplier=http["backoff_base_seconds"], max=http["backoff_max_seconds"]
        ),
        stop=stop_after_attempt(attempts),
        reraise=True,
    )
    def _do() -> dict | None:
        with _mk_client(timeout=timeout, extra_headers=headers) as client:
            r = client.get(url, params=params)
            if r.status_code == 429:
                if retry_on_429:
                    raise RetryableHTTP(f"429 for {url}")
                return None
            if r.status_code >= 500:
                raise RetryableHTTP(f"{r.status_code} for {url}")
            if r.status_code >= 400:
                return None
            return r.json()

    try:
        result = _do()
    except Exception:
        return None
    else:
        if result is not None:
            time.sleep(http.get("polite_delay_seconds", 1.0))
    return result
