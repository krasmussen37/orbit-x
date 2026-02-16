"""Runtime configuration helpers for orbit-x."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml

DEFAULT_CONFIG_FILENAME = "config.yaml"
DEFAULT_CONFIG_TEMPLATE_PATH = Path(__file__).with_name("config.default.yaml")
DEFAULT_API_KEYS_ENV_VARS = {
    "socialdata": "SOCIALDATA_KEY",
    "x_bearer": "X_BEARER_TOKEN",
    "xai": "XAI_API_KEY",
    "telegram_bot_token": "TELEGRAM_BOT_TOKEN",
    "telegram_chat_id": "TELEGRAM_CHAT_ID",
}


def resolve_orbit_x_home(home: str | Path | None = None) -> Path:
    """Resolve runtime home directory from arg, env, or default."""
    if home is not None:
        return Path(home).expanduser()
    env_home = os.environ.get("ORBIT_X_HOME")
    if env_home:
        return Path(env_home).expanduser()
    return Path.home() / ".orbit-x"


def get_config_path(home: str | Path | None = None) -> Path:
    """Return the config path for the runtime home."""
    return resolve_orbit_x_home(home) / DEFAULT_CONFIG_FILENAME


def build_default_config(home: str | Path | None = None) -> dict[str, Any]:
    """Build default config values for the given runtime home."""
    runtime_home = resolve_orbit_x_home(home)
    data_dir = runtime_home / "data"
    template = {}
    if DEFAULT_CONFIG_TEMPLATE_PATH.exists():
        loaded = yaml.safe_load(DEFAULT_CONFIG_TEMPLATE_PATH.read_text(encoding="utf-8")) or {}
        if isinstance(loaded, dict):
            template = loaded

    template_api_keys = template.get("api_keys_env_vars")
    if not isinstance(template_api_keys, dict):
        template_api_keys = {}

    api_key_vars = dict(DEFAULT_API_KEYS_ENV_VARS)
    api_key_vars.update({str(k): str(v) for k, v in template_api_keys.items()})

    return {
        "db_path": str(data_dir / "social_graph.db"),
        "log_dir": str(runtime_home / "logs"),
        "cache_dir": str(runtime_home / "cache"),
        "api_keys_env_vars": api_key_vars,
    }


def _normalize_path(raw_value: str | Path, runtime_home: Path) -> Path:
    path = Path(os.path.expandvars(str(raw_value))).expanduser()
    if not path.is_absolute():
        path = runtime_home / path
    return path


def load_config(config_path: str | Path | None = None) -> dict[str, Any]:
    """Load config.yaml if present; otherwise return defaults.

    Missing keys are backfilled from defaults.
    """
    if config_path is None:
        cfg_path = get_config_path()
    else:
        cfg_path = Path(config_path).expanduser()

    runtime_home = cfg_path.parent
    config = build_default_config(runtime_home)

    if cfg_path.exists():
        raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
        if not isinstance(raw, dict):
            raise ValueError(f"Config must be a mapping: {cfg_path}")
        config.update(raw)

    config["db_path"] = str(_normalize_path(config["db_path"], runtime_home))
    config["log_dir"] = str(_normalize_path(config["log_dir"], runtime_home))
    config["cache_dir"] = str(_normalize_path(config["cache_dir"], runtime_home))

    api_keys = config.get("api_keys_env_vars")
    if not isinstance(api_keys, dict):
        api_keys = {}
    merged_keys = dict(DEFAULT_API_KEYS_ENV_VARS)
    merged_keys.update({str(k): str(v) for k, v in api_keys.items()})
    config["api_keys_env_vars"] = merged_keys

    return config


def write_config(
    config: dict[str, Any],
    config_path: str | Path | None = None,
    overwrite: bool = False,
) -> Path:
    """Write config.yaml, optionally refusing to overwrite existing file."""
    if config_path is None:
        cfg_path = get_config_path()
    else:
        cfg_path = Path(config_path).expanduser()

    if cfg_path.exists() and not overwrite:
        raise FileExistsError(f"Config already exists: {cfg_path}")

    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
    return cfg_path


def get_data_dir(config: dict[str, Any] | None = None) -> Path:
    """Get runtime data directory derived from db_path."""
    cfg = config or load_config()
    return Path(cfg["db_path"]).expanduser().parent
