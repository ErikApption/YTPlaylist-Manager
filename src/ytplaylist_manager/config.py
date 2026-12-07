"""Configuration loading and validation.

The user describes their playlists in a YAML file (default: ``config.yaml`` in
the project root). This module parses that file into validated models so the
rest of the app can rely on well-formed data.
"""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, Field, field_validator


class Settings(BaseModel):
    """Optional behavioural settings."""

    page_size: int = Field(default=25, ge=1, le=50)
    skip_duplicates: bool = True


class AppConfig(BaseModel):
    """Top-level configuration model."""

    reference_playlists: list[str] = Field(default_factory=list)
    target_playlists: list[str] = Field(default_factory=list)
    settings: Settings = Field(default_factory=Settings)

    @field_validator("reference_playlists", "target_playlists")
    @classmethod
    def _clean_names(cls, names: list[str]) -> list[str]:
        cleaned: list[str] = []
        seen: set[str] = set()
        for name in names:
            name = name.strip()
            if not name:
                raise ValueError("playlist names must not be blank")
            if name.casefold() in seen:
                raise ValueError(f"duplicate playlist name: {name}")
            seen.add(name.casefold())
            cleaned.append(name)
        return cleaned

    @property
    def all_playlist_names(self) -> list[str]:
        """Every distinct configured name (reference and target)."""
        distinct: dict[str, str] = {}
        for name in [*self.reference_playlists, *self.target_playlists]:
            distinct.setdefault(name.casefold(), name)
        return list(distinct.values())


class ConfigError(Exception):
    """Raised when the configuration file is missing or invalid."""


def default_config_path() -> Path:
    """Return the default location of ``config.yaml`` (project root)."""
    # src/ytplaylist_manager/config.py -> project root is three parents up.
    return Path(__file__).resolve().parents[2] / "config.yaml"


def load_config(path: str | Path | None = None) -> AppConfig:
    """Load and validate the YAML configuration.

    Args:
        path: Path to the YAML file. Defaults to ``config.yaml`` in the project
            root.

    Raises:
        ConfigError: If the file is missing, unparsable, or fails validation.
    """
    config_path = Path(path) if path is not None else default_config_path()

    if not config_path.exists():
        raise ConfigError(
            f"Configuration file not found: {config_path}\n"
            "Copy 'config.example.yaml' to 'config.yaml' and edit it."
        )

    try:
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"Could not parse YAML in {config_path}: {exc}") from exc

    if not isinstance(raw, dict):
        raise ConfigError(f"Top-level YAML in {config_path} must be a mapping.")

    try:
        return AppConfig.model_validate(raw)
    except Exception as exc:  # pydantic ValidationError and friends
        raise ConfigError(f"Invalid configuration in {config_path}:\n{exc}") from exc
