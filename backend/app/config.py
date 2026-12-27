"""Company configuration loader.

Config is a merge of ``config/default.json`` and an optional company file
(``COMPANY_CONFIG`` env var or ``config/company.json``). Only company identity
lives here today; work types, checklists and recurrence rules are data inside
the product (types page) or generated demo data.
"""

from __future__ import annotations

import copy
import ipaddress
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = ROOT / "config" / "default.json"
DEFAULT_ATTACHMENTS_DIR = ROOT / "data" / "attachments"
SUPPORTED_CONFIG_VERSION = 1


class ConfigError(ValueError):
    """Raised when configuration is missing or invalid."""


@dataclass(frozen=True)
class AiConfig:
    provider: str = "none"
    model: str = ""
    base_url: str = ""
    timeout_s: float = 30.0
    api_key: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class SttConfig:
    provider: str = "none"
    model: str = ""
    base_url: str = ""
    timeout_s: float = 30.0
    api_key: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class VisibilityConfig:
    workers_see_all: bool = False


@dataclass(frozen=True)
class CompanyConfig:
    name: str
    slug: str
    config_version: int
    # Read-only machine token from ``export.service_token`` in the company
    # file (``WD_EXPORT_TOKEN`` env overrides it; never in default.json).
    export_token: str | None = None
    # Optional config override for ``WD_TEST_MODE`` (env wins when set).
    test_mode: bool = False
    ai: AiConfig = field(default_factory=AiConfig)
    stt: SttConfig = field(default_factory=SttConfig)
    visibility: VisibilityConfig = field(default_factory=VisibilityConfig)
    # Flat shortcut for programmatic callers; ``None`` uses ``visibility``.
    workers_see_all: bool | None = None



def _validate_local_url(field_name: str, url: str) -> str:
    from urllib.parse import urlparse

    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ConfigError(f"{field_name} must be an http(s) URL")
    if parsed.username or parsed.password:
        raise ConfigError(f"{field_name} must not embed credentials")
    host = parsed.hostname.lower()
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_loopback or ip.is_private or ip.is_link_local:
            return url
        raise ConfigError(f"{field_name} must be a loopback or private-LAN URL")
    except ValueError:
        pass
    if (
        host == "localhost"
        or host.endswith(".localhost")
        or host == "host.docker.internal"
        or "." not in host
        or host.endswith(".local")
        or host.endswith(".lan")
        or host.endswith(".internal")
    ):
        return url
    raise ConfigError(f"{field_name} must be a loopback or private-LAN URL")


def _assistant_block(
    raw: dict[str, Any], name: str, env_prefix: str, cls: type
) -> Any:
    block = raw.get(name)
    if block is None:
        block = {}
    if not isinstance(block, dict):
        raise ConfigError(f"{name} must be an object")
    if block.get("api_key") not in (None, ""):
        raise ConfigError(
            f"{name}.api_key must be set via {env_prefix}_API_KEY, not config"
        )

    def pick(env_key: str, default: Any, *, flag: bool = False) -> Any:
        env_name = f"{env_prefix}_{env_key}"
        if env_name in os.environ:
            value = os.environ[env_name]
            if flag:
                return bool(value.strip())
            return value
        return default

    provider = pick("PROVIDER", block.get("provider", "none"))
    if not isinstance(provider, str):
        raise ConfigError(f"{name}.provider must be a string")
    provider = provider.strip().lower()
    if provider not in ("none", "local"):
        raise ConfigError(f"{name}.provider must be 'none' or 'local'")
    model = pick("MODEL", block.get("model", ""))
    base_url = pick("BASE_URL", block.get("base_url", ""))
    if not isinstance(model, str) or not isinstance(base_url, str):
        raise ConfigError(f"{name}.model and {name}.base_url must be strings")
    model = model.strip()
    base_url = base_url.strip().rstrip("/")
    timeout_raw = pick("TIMEOUT_S", block.get("timeout_s", 30))
    if isinstance(timeout_raw, bool):
        raise ConfigError(f"{name}.timeout_s must be a number")
    try:
        timeout_s = float(timeout_raw)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{name}.timeout_s must be a number") from exc
    if not 0 < timeout_s <= 300:
        raise ConfigError(f"{name}.timeout_s must be between 0 and 300")
    if base_url:
        base_url = _validate_local_url(f"{name}.base_url", base_url)
    if provider == "local":
        if not model:
            raise ConfigError(f"{name}.model is required when provider is local")
        if not base_url:
            raise ConfigError(f"{name}.base_url is required when provider is local")
    api_key = os.environ.get(f"{env_prefix}_API_KEY", "").strip() or None
    return cls(
        provider=provider,
        model=model,
        base_url=base_url,
        timeout_s=timeout_s,
        api_key=api_key,
    )


def ask_enabled(config: CompanyConfig) -> bool:
    return config.ai.provider == "local" and bool(config.ai.base_url)


def stt_enabled(config: CompanyConfig) -> bool:
    return config.stt.provider == "local" and bool(config.stt.base_url)


def workers_see_all_enabled(config: CompanyConfig) -> bool:
    """Worker visibility switch: env overrides config; default false."""
    for name in ("WD_WORKERS_SEE_ALL", "WD_VISIBILITY_WORKERS_SEE_ALL"):
        raw = os.environ.get(name)
        if raw is not None and raw.strip() != "":
            return raw.strip().lower() in ("1", "true", "yes", "on")
    if config.workers_see_all is not None:
        return bool(config.workers_see_all)
    return bool(config.visibility.workers_see_all)


def _read_json(path: Path) -> dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError(f"config not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ConfigError(f"invalid config {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"config root must be an object: {path}")
    return raw


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def load_config(path: str | Path | None = None) -> CompanyConfig:
    base = _read_json(DEFAULT_CONFIG_PATH)
    base_export = base.get("export")
    if isinstance(base_export, dict) and str(
        base_export.get("service_token") or ""
    ).strip():
        raise ConfigError(
            "export.service_token must not be set in config/default.json; "
            "use WD_EXPORT_TOKEN or config/company.json"
        )
    company_path = Path(path) if path else None
    if company_path is None and os.environ.get("COMPANY_CONFIG"):
        company_path = Path(os.environ["COMPANY_CONFIG"])
    if company_path is None:
        candidate = ROOT / "config" / "company.json"
        if candidate.exists():
            company_path = candidate
    raw = _deep_merge(base, _read_json(company_path)) if company_path else base

    version = raw.get("config_version")
    if version != SUPPORTED_CONFIG_VERSION:
        raise ConfigError(f"unsupported config_version: {version!r}")
    company = raw.get("company") or {}
    name = str(company.get("name") or "").strip()
    slug = str(company.get("slug") or "").strip()
    if not name or not slug:
        raise ConfigError("company.name and company.slug are required")
    export_raw = raw.get("export")
    export_token: str | None = None
    if export_raw is not None:
        if not isinstance(export_raw, dict):
            raise ConfigError("export must be an object")
        value = export_raw.get("service_token")
        if value is not None:
            if not isinstance(value, str):
                raise ConfigError("export.service_token must be a string")
            export_token = value.strip() or None
    test_raw = raw.get("test_mode", False)
    if not isinstance(test_raw, bool):
        raise ConfigError("test_mode must be a boolean")
    visibility_raw = raw.get("visibility", {})
    if not isinstance(visibility_raw, dict):
        raise ConfigError("visibility must be an object")
    see_all_raw = visibility_raw.get("workers_see_all", False)
    if not isinstance(see_all_raw, bool):
        raise ConfigError("visibility.workers_see_all must be a boolean")
    return CompanyConfig(
        name=name,
        slug=slug,
        config_version=int(version),
        export_token=export_token,
        test_mode=test_raw,
        ai=_assistant_block(raw, "ai", "WD_AI", AiConfig),
        stt=_assistant_block(raw, "stt", "WD_STT", SttConfig),
        visibility=VisibilityConfig(workers_see_all=see_all_raw),
    )


def load_default_config() -> CompanyConfig:
    return load_config()


def attachments_dir() -> Path:
    """Directory for uploaded image files (``ATTACHMENTS_DIR`` overrides the default)."""
    raw = os.environ.get("ATTACHMENTS_DIR")
    if raw:
        return Path(raw).expanduser().resolve()
    return DEFAULT_ATTACHMENTS_DIR
