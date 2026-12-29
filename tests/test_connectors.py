"""Conectores: normalización sobre respuestas REALES capturadas (tests/fixtures) y descarga con HTTP simulado."""
from datetime import UTC, date, datetime

import httpx
import respx
from conftest import load

from funding_radar.analyzer.textutils import html_to_text
from funding_radar.connectors.base import SourceSpec
from funding_radar.connectors.bdns import BDNSConnector
from funding_radar.connectors.cascade_hub import CascadeHubConnector, pick_official_link
from funding_radar.connectors.eu_ft import EUFundingTendersConnector
from funding_radar.http.client import PoliteClient
from funding_radar.schemas import (
    FactStatus,
    FundingType,
    OpportunityCategory,
    RawCall,
)

NOW = datetime(2026, 11, 25, tzinfo=UTC)
BDNS = "https://www.infosubvenciones.es/bdnstrans/api"
EU = "https://api.tech.ec.europa.eu/search-api/prod/rest/search"


def bdns_raw(num: str) -> RawCall:
    return RawCall(source_key="bdns", external_id=num, url=f"https://www.infosubvenciones.es/bdnstrans/GE/es/convocatorias/{num}",
                   title="", payload={"detail": load(f"bdns_detail_{num}.json"), "detail_api_url": "api"}, fetched_at=NOW)


class TestBDNS:
    c = BDNSConnector(SourceSpec("bdns", BDNS), client=None)  # type: ignore[arg-type]

    def test_open_call_with_dates_is_verified(self):
        r = self.c.normalize(bdns_raw("944166"))
        assert r.deadline.value == date(2027, 2, 26) and r.deadline.status == FactStatus.VERIFIED
        assert r.open_date.value == date(2027, 1, 1)
        assert r.total_budget_eur.value == 200000 and r.total_budget_eur.status == FactStatus.VERIFIED
        assert "no importe por beneficiario" in r.total_budget_eur.note
        assert r.individual_max_eur.status == FactStatus.UNKNOWN  # BDNS no lo publica: no se inventa
        assert r.funding_type.value == FundingType.GRANT
        assert r.regions.value == ["ES22 - COMUNIDAD FORAL DE NAVARRA"]
        assert r.official_url.value.startswith("https://www.navarra.es")
        assert all(e.source_url for e in r.deadline.evidence)

    def test_relative_deadline_kept_as_text(self):
        r = self.c.normalize(bdns_raw("944325"))
        assert r.deadline.status == FactStatus.UNKNOWN
        assert "2 meses" in r.deadline_text
        # Instrumento "subvención" pero el título habla de "ayudas y premios" -> mixto, estimado
        assert r.funding_type.value == FundingType.MIXED and r.funding_type.status == FactStatus.ESTIMATED

    def test_direct_grant_flagged(self):
        r = self.c.normalize(RawCall(source_key="bdns", external_id="943896", url="u", title="",
                                     payload={"detail": load("bdns_detail.json")}, fetched_at=NOW))
        assert any("concesión directa" in x.lower() for x in r.requirements)

    @respx.mock
    def test_fetch_search_detail_and_partial_errors(self, settings):
        search = load("bdns_search.json")
        respx.get(f"{BDNS}/convocatorias/busqueda").mock(return_value=httpx.Response(200, json=search))

        def detail(request):
            num = request.url.params["numConv"]
            try:
                return httpx.Response(200, json=load(f"bdns_detail_{num}.json"))
            except FileNotFoundError:
                return httpx.Response(404)
        respx.get(f"{BDNS}/convocatorias").mock(side_effect=detail)
        spec = SourceSpec("bdns", BDNS, min_interval_s=0, config={"purpose_ids": [17], "beneficiary_type_ids": [3]})
        conn = BDNSConnector(spec, PoliteClient(settings))
        raws = list(conn.fetch())
        assert [r.external_id for r in raws] == [c["numeroConvocatoria"] for c in search["content"]]
        assert sum("detail" in r.payload for r in raws) == 3
        assert len(conn.errors) == 2  # los detalles 404 se registran, no detienen el rastreo
        req = respx.calls[0].request
        assert req.url.params["tiposBeneficiario"] == "3" and req.url.params["finalidad"] == "17"
        assert "/" in req.url.params["fechaDesde"]  # formato dd/mm/aaaa


class TestEUFundingTenders:
    c = EUFundingTendersConnector(SourceSpec("eu_ft", EU), client=None)  # type: ignore[arg-type]

    def _raw(self, fixture: str, i: int) -> RawCall:
        r = load(fixture)["results"][i]
        md = r["metadata"]
        title = md["callTitle"][0] if md["type"][0] == "8" else md["title"][0]
        return RawCall(source_key="eu_ft", external_id=r["url"].rsplit("/", 1)[-1], url=r["url"], title=title,
                       payload={"metadata": md}, fetched_at=NOW)

    def test_competitive_call_cascade(self):
        r = self.c.normalize(self._raw("eu_competitive_calls.json", 0))
        assert r.category.value == OpportunityCategory.CASCADE_FSTP
        assert r.total_budget_eur.value == 2_000_000 and r.total_budget_eur.status == FactStatus.VERIFIED
        assert r.deadline.value == date(2026, 6, 28)
        # La API dice "open" pero el plazo ya venció: el estado publicado se conserva pero no se usa
        assert r.status_reported == "open"
        assert r.participation.status == FactStatus.UNKNOWN  # "at least three closed financial years" no es consorcio
        assert r.official_url.value.startswith("https://ec.europa.eu/")

    def test_grant_topic_per_project_not_individual(self):
        r = self.c.normalize(self._raw("eu_grant_topics.json", 0))
        assert r.per_project_max_eur.known
        assert r.individual_max_eur.status == FactStatus.UNKNOWN
        assert r.funding_type.value == FundingType.GRANT

    @respx.mock
    def test_fetch_multipart_query(self, settings):
        route = respx.post(EU).mock(return_value=httpx.Response(200, json=load("eu_competitive_calls.json")))
        spec = SourceSpec("eu_ft", EU, min_interval_s=0, config={"types": ["8"], "page_size": 2, "max_pages": 1})
        raws = list(EUFundingTendersConnector(spec, PoliteClient(settings)).fetch())
        assert len(raws) == 2
        body = route.calls[0].request.content.decode()
        assert 'name="query"' in body and '"type": ["8"]' in body and route.calls[0].request.url.params["apiKey"] == "SEDIA"


class TestCascadeHub:
    def test_lead_only_and_estimated(self):
        p = load("cascade_posts.json")[0]
        raw = RawCall(source_key="cascade_hub", external_id=str(p["id"]), url=p["link"],
                      title=html_to_text(p["title"]["rendered"]),
                      payload={"official_link": pick_official_link(p["content"]["rendered"])},
                      text=html_to_text(p["content"]["rendered"]), fetched_at=NOW)
        r = CascadeHubConnector(SourceSpec("cascade_hub", "https://cascadefunding.eu"), client=None).normalize(raw)  # type: ignore[arg-type]
        assert r.lead_only
        assert r.individual_max_eur.value == 30000 and r.individual_max_eur.status == FactStatus.ESTIMATED
        assert r.total_budget_eur.value == 11_500_000
        assert r.official_url.value and "cascadefunding" not in r.official_url.value
        for f in (r.individual_max_eur, r.total_budget_eur, r.funding_type, r.category):
            assert f.status != FactStatus.VERIFIED  # nunca verificado desde un agregador

    @respx.mock
    def test_fetch_skips_non_call_posts(self, settings):
        respx.get("https://cascadefunding.eu/wp-json/wp/v2/posts").mock(
            side_effect=[httpx.Response(200, json=load("cascade_posts.json")), httpx.Response(400, json={})])
        spec = SourceSpec("cascade_hub", "https://cascadefunding.eu", min_interval_s=0, config={"max_pages": 2})
        conn = CascadeHubConnector(spec, PoliteClient(settings))
        titles = [r.title for r in conn.fetch()]
        assert titles == ["SECURE 2nd Open Call – CRA Compliance Funding"]  # el webinar se descarta
        assert conn.errors == []


@respx.mock
def test_bdns_filters_by_organ_and_admin_type(settings):
    route = respx.get(f"{BDNS}/convocatorias/busqueda").mock(
        return_value=httpx.Response(200, json={"content": [], "last": True}))
    spec = SourceSpec("bdns_cantabria", BDNS, min_interval_s=0,
                      config={"organ_ids": [3859, 6202], "admin_type": "A", "beneficiary_type_ids": [3]})
    assert list(BDNSConnector(spec, PoliteClient(settings)).fetch()) == []
    params = route.calls[0].request.url.params
    assert params["organos"] == "3859,6202" and params["tipoAdministracion"] == "A" and "finalidad" not in params
