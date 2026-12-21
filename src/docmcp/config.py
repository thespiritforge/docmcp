"""Configuration loading and validation.

The configuration is a YAML file validated by pydantic models. Secrets are
never stored in it: the file only names the environment variables that hold
them (`*_env` keys). Unknown keys are rejected, so a typo fails at start-up.
"""

from __future__ import annotations

import base64
import os
import ssl
from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from croniter import croniter
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

DEFAULT_CONFIG_PATHS = ("./docmcp.yaml", "/etc/docmcp/docmcp.yaml")

SourceType = Literal["azure-devops", "github", "confluence", "local"]
Trust = Literal["curated", "converted"]
SourceName = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9._-]{0,63}$")]

REQUIRED_BY_TYPE: dict[str, tuple[str, ...]] = {
    "azure-devops": ("base_url", "project", "repo"),
    "github": ("slug",),
    "confluence": ("base_url", "space", "page_id"),
    "local": ("path",),
}

DEFAULT_QUERY_PREFIX = (
    "Instruct: Given a question about internal documentation, retrieve the documents that answer it\nQuery: "
)


class ConfigError(ValueError):
    """Raised when the configuration is invalid."""


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


def require_env(name: str | None) -> str:
    """Return the value of a secret environment variable, or fail with its name."""
    if not name:
        raise ConfigError("a secret environment variable name is missing in the configuration")
    value = os.environ.get(name, "")
    if not value:
        raise ConfigError(f"environment variable {name} is not set or empty")
    return value


class AuthConfig(_Model):
    type: Literal["none", "basic", "bearer"] = "none"
    token_env: str | None = None
    username_env: str | None = None
    password_env: str | None = None

    def headers(self) -> dict[str, str]:
        """Build the Authorization header from the environment."""
        if self.type == "bearer":
            return {"Authorization": f"Bearer {require_env(self.token_env)}"}
        if self.type == "basic":
            user = os.environ.get(self.username_env, "") if self.username_env else ""
            raw = f"{user}:{require_env(self.password_env)}".encode()
            return {"Authorization": "Basic " + base64.b64encode(raw).decode()}
        return {}


class ProxyConfig(_Model):
    http: str | None = None
    https: str | None = None


class ListenConfig(_Model):
    host: str = "0.0.0.0"
    port: int = Field(default=8080, ge=1, le=65535)


class SourceConfig(_Model):
    name: SourceName
    type: SourceType
    description: str | None = None
    schedule: str | None = None
    trust: Trust = "curated"
    proxy: bool = True
    auth: AuthConfig = Field(default_factory=AuthConfig)
    ca_bundle: str | None = None
    tls_verify: bool = True
    # Git sources (azure-devops, github)
    base_url: str | None = None
    project: str | None = None
    repo: str | None = None
    slug: str | None = None
    ref: str = "main"
    api_version: str = "7.0"
    web_url: str | None = None
    paths: list[str] = Field(default_factory=lambda: ["doc/"])
    exclude: list[str] = Field(default_factory=lambda: ["doc/README.md"])
    # Confluence
    space: str | None = None
    page_id: str | None = None
    depth: int = Field(default=-1, ge=-1)
    # Local folder
    path: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _confluence_defaults(cls, data: Any) -> Any:
        """Confluence pages have no `doc/` folder and no frontmatter."""
        if isinstance(data, dict) and data.get("type") == "confluence":
            data = {"trust": "converted", "paths": [""], "exclude": [], **data}
        return data

    @field_validator("schedule")
    @classmethod
    def _valid_cron(cls, value: str | None) -> str | None:
        if value and not croniter.is_valid(value):
            raise ValueError(f"invalid cron expression {value!r}")
        return value

    @field_validator("base_url")
    @classmethod
    def _strip_slash(cls, value: str | None) -> str | None:
        return value.rstrip("/") if value else value

    @field_validator("page_id", mode="before")
    @classmethod
    def _page_id_as_text(cls, value: Any) -> Any:
        return str(value) if isinstance(value, int) else value

    @field_validator("paths")
    @classmethod
    def _normalize_paths(cls, value: list[str]) -> list[str]:
        prefixes = [p.strip().strip("/") for p in value]
        return [f"{p}/" if p else "" for p in prefixes] or [""]

    @field_validator("exclude")
    @classmethod
    def _normalize_exclude(cls, value: list[str]) -> list[str]:
        return [p.strip("/") for p in value]

    @model_validator(mode="after")
    def _required_for_type(self) -> SourceConfig:
        missing = [key for key in REQUIRED_BY_TYPE[self.type] if not getattr(self, key)]
        if missing:
            raise ValueError(f"a {self.type} source needs {missing}")
        return self


class EmbeddingsConfig(_Model):
    enabled: bool = False
    base_url: str | None = None
    api_key_env: str | None = None
    model: str = "qwen3-embedding"
    batch_size: int = Field(default=16, ge=1)
    timeout: float = Field(default=30.0, gt=0)
    query_timeout: float = Field(default=5.0, gt=0)
    max_input_chars: int = Field(default=8000, ge=100)
    query_prefix: str = DEFAULT_QUERY_PREFIX
    rerank_enabled: bool = False
    rerank_model: str = "qwen3-reranker"
    rerank_top_k: int = Field(default=30, ge=1)

    @model_validator(mode="after")
    def _needs_base_url(self) -> EmbeddingsConfig:
        if self.enabled and not self.base_url:
            raise ValueError("base_url is required when embeddings are enabled")
        return self


class SearchConfig(_Model):
    default_limit: int = Field(default=10, ge=1)
    max_limit: int = Field(default=50, ge=1)
    snippet_tokens: int = Field(default=24, ge=1, le=64)
    curated_boost: float = Field(default=1.2, gt=0)


class Config(_Model):
    data_dir: Path = Path("data")
    listen: ListenConfig = Field(default_factory=ListenConfig)
    auth_token_env: str | None = None
    allowed_origins: list[str] | None = None
    max_request_body_size: int = Field(default=1024 * 1024, ge=1024)
    proxy: ProxyConfig = Field(default_factory=ProxyConfig)
    ca_bundle: str | None = None
    max_file_bytes: int = Field(default=1024 * 1024, ge=1)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    search: SearchConfig = Field(default_factory=SearchConfig)
    embeddings: EmbeddingsConfig = Field(default_factory=EmbeddingsConfig)
    sources: list[SourceConfig] = Field(default_factory=list)

    @model_validator(mode="after")
    def _unique_names(self) -> Config:
        names = [s.name for s in self.sources]
        duplicates = sorted({n for n in names if names.count(n) > 1})
        if duplicates:
            raise ValueError(f"duplicate source names: {duplicates}")
        return self

    @property
    def db_path(self) -> Path:
        return self.data_dir / "docmcp.db"

    def source(self, name: str) -> SourceConfig:
        for src in self.sources:
            if src.name == name:
                return src
        raise ConfigError(f"unknown source {name!r}")

    def auth_token(self) -> str | None:
        """The bearer token required on /mcp, or None when the endpoint is open."""
        return require_env(self.auth_token_env) if self.auth_token_env else None

    def ssl_context(self, source: SourceConfig | None = None) -> ssl.SSLContext | bool:
        """TLS verification setting for outgoing calls."""
        if source is not None and not source.tls_verify:
            return False
        bundle = (source.ca_bundle if source else None) or self.ca_bundle
        if bundle:
            return ssl.create_default_context(cafile=bundle)
        return True


def _format_errors(exc: ValidationError) -> str:
    lines = []
    for err in exc.errors():
        where = ".".join(str(part) for part in err["loc"]) or "config"
        message = err["msg"].removeprefix("Value error, ")
        lines.append(f"{where}: {message}")
    return "; ".join(lines)


def config_from_dict(raw: dict[str, Any]) -> Config:
    """Validate a configuration mapping. Raises ConfigError with one line per problem."""
    if not isinstance(raw, dict):
        raise ConfigError("the configuration must be a mapping")
    try:
        cfg = Config.model_validate(raw)
    except ValidationError as exc:
        raise ConfigError(_format_errors(exc)) from exc
    cfg.auth_token()  # fail at load time: an unset token must not open the endpoint
    return cfg


def load_config(path: str | os.PathLike[str] | None = None) -> Config:
    """Load the configuration from `path`, $DOCMCP_CONFIG or a default location."""
    candidate = path or os.environ.get("DOCMCP_CONFIG")
    if not candidate:
        candidate = next((p for p in DEFAULT_CONFIG_PATHS if Path(p).is_file()), None)
    if not candidate:
        raise ConfigError("no configuration file: pass --config or set DOCMCP_CONFIG")
    file = Path(candidate)
    try:
        raw = yaml.safe_load(file.read_text(encoding="utf-8")) or {}
    except OSError as exc:
        raise ConfigError(f"cannot read {file}: {exc}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"{file} is not valid YAML: {exc}") from exc
    return config_from_dict(raw)
