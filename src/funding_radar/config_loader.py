"""Carga de configuración de negocio: YAML por defecto + sobrescrituras en BD (`app_settings`)."""
from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy.orm import Session

from funding_radar.models import AppSetting
from funding_radar.settings import get_settings

CONFIG_FILES = {"company": "company_profile.yaml", "scoring": "scoring.yaml", "sources": "sources.yaml",
                "client_segments": "client_segments.yaml", "curated_calls": "curated_calls.yaml"}


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_yaml(name: str, config_dir: Path | None = None) -> dict[str, Any]:
    config_dir = config_dir or get_settings().config_dir
    path = Path(config_dir) / CONFIG_FILES[name]
    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def load_config(name: str, session: Session | None = None, config_dir: Path | None = None) -> dict[str, Any]:
    data = load_yaml(name, config_dir)
    if session is not None:
        row = session.get(AppSetting, name)
        if row and isinstance(row.value, dict):
            data = _deep_merge(data, row.value)
    return data


def save_override(session: Session, name: str, value: dict[str, Any]) -> dict[str, Any]:
    if name not in ("company", "scoring"):
        raise ValueError("Sólo se pueden sobrescribir 'company' y 'scoring'")
    row = session.get(AppSetting, name)
    if row is None:
        row = AppSetting(key=name, value=value)
        session.add(row)
    else:
        row.value = _deep_merge(row.value or {}, value)
    session.flush()
    return load_config(name, session)
