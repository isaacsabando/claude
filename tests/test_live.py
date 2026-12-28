"""Pruebas contra las APIs reales (desactivadas por defecto). Ejecutar con: FR_LIVE_TESTS=1 pytest -m live"""
import pytest
from conftest import live_enabled

from funding_radar.connectors.base import SourceSpec
from funding_radar.connectors.bdns import BDNSConnector
from funding_radar.connectors.cascade_hub import CascadeHubConnector
from funding_radar.connectors.eu_ft import EUFundingTendersConnector
from funding_radar.http.client import PoliteClient

pytestmark = [pytest.mark.live, pytest.mark.skipif(not live_enabled(), reason="FR_LIVE_TESTS != 1")]


def _first(conn, n=3):
    out = []
    for raw in conn.fetch():
        out.append(conn.normalize(raw))
        if len(out) >= n:
            break
    return out


def test_bdns_live(settings):
    conn = BDNSConnector(SourceSpec("bdns", "https://www.infosubvenciones.es/bdnstrans/api", min_interval_s=1.0,
                                    config={"lookback_days": 7, "purpose_ids": [17], "beneficiary_type_ids": [3],
                                            "max_pages": 1, "page_size": 5}), PoliteClient(settings))
    recs = _first(conn)
    assert recs and all(r.title and r.source_url for r in recs)


def test_eu_ft_live(settings):
    conn = EUFundingTendersConnector(SourceSpec("eu_ft", "https://api.tech.ec.europa.eu/search-api/prod/rest/search",
                                                min_interval_s=2.0, config={"types": ["8"], "page_size": 5, "max_pages": 1}),
                                     PoliteClient(settings))
    recs = _first(conn)
    assert recs and all(r.official_url.value for r in recs)


def test_cascade_hub_live(settings):
    conn = CascadeHubConnector(SourceSpec("cascade_hub", "https://cascadefunding.eu", min_interval_s=3.0,
                                          config={"per_page": 5, "max_pages": 1}), PoliteClient(settings))
    assert all(r.lead_only for r in _first(conn))
