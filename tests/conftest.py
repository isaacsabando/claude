from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from funding_radar.models import Base
from funding_radar.settings import Settings

FIX = Path(__file__).parent / "fixtures"
ROOT = Path(__file__).parent.parent


def load(name: str):
    p = FIX / name
    return json.loads(p.read_text()) if p.suffix == ".json" else p.read_bytes()


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("FR_CONFIG_DIR", str(ROOT / "config"))
    monkeypatch.setenv("FR_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("FR_DATABASE_URL", "sqlite://")
    from funding_radar.settings import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(data_dir=tmp_path / "data", config_dir=ROOT / "config", respect_robots_txt=False,
                    default_min_interval_s=0, http_max_retries=2, database_url="sqlite://")


@pytest.fixture
def session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine, expire_on_commit=False)()
    yield s
    s.close()


@pytest.fixture
def company():
    from funding_radar.config_loader import load_yaml

    cfg = load_yaml("company", ROOT / "config")
    # Las pruebas usan una región fija (Galicia) para no depender del perfil real configurado.
    cfg["company"] = {**cfg["company"], "region_nuts2": "ES11", "region_name": "Galicia"}
    return cfg


@pytest.fixture
def scoring():
    from funding_radar.config_loader import load_yaml

    return load_yaml("scoring", ROOT / "config")


def live_enabled() -> bool:
    return os.environ.get("FR_LIVE_TESTS") == "1"
