"""Pipeline extremo a extremo (fuentes simuladas con respuestas reales) + API + notificaciones + feedback."""
from datetime import date

import httpx
import pytest
import respx
from conftest import load
from fastapi.testclient import TestClient

from funding_radar.crawler.runner import Pipeline, sync_sources_from_yaml
from funding_radar.http.client import EvidenceStore, PoliteClient
from funding_radar.models import Call, CrawlRun, Notification, RawDocument, Source

BDNS = "https://www.infosubvenciones.es/bdnstrans/api"
EU = "https://api.tech.ec.europa.eu/search-api/prod/rest/search"
TODAY = date(2026, 11, 25)


def mock_sources():
    respx.get(f"{BDNS}/convocatorias/busqueda").mock(return_value=httpx.Response(200, json=load("bdns_search.json")))

    def detail(request):
        try:
            return httpx.Response(200, json=load(f"bdns_detail_{request.url.params['numConv']}.json"))
        except FileNotFoundError:
            return httpx.Response(404)
    respx.get(f"{BDNS}/convocatorias").mock(side_effect=detail)

    def doc(request):
        if request.url.params["idDocumento"] == "1562037":
            return httpx.Response(200, content=load("eibt_convocatoria.pdf"), headers={"content-type": "application/octet-stream"})
        return httpx.Response(404)
    respx.get(f"{BDNS}/convocatorias/documentos").mock(side_effect=doc)
    respx.post(EU).mock(side_effect=lambda req: httpx.Response(
        200, json=load("eu_competitive_calls.json" if '"8"' in req.content.decode() else "eu_grant_topics.json")))
    respx.get("https://cascadefunding.eu/wp-json/wp/v2/posts").mock(
        side_effect=[httpx.Response(200, json=load("cascade_posts.json")), httpx.Response(400, json={})])


@pytest.fixture
def pipeline(session, settings, tmp_path):
    sync_sources_from_yaml(session)
    for s in session.query(Source).all():
        s.min_interval_s = 0
        if s.key == "bdns":
            s.config = {**s.config, "purpose_ids": [17]}
        if s.key in ("bdns_cantabria", "bdns_asturias", "bdns_cdti", "bdns_estatal_abiertas", "curated",
                     "retos_privados"):
            # mismas respuestas simuladas que bdns (o fichas locales): se prueban aparte
            s.status = "paused"
    session.commit()
    return Pipeline(session, client=PoliteClient(settings), evidence=EvidenceStore(tmp_path / "ev"), today=TODAY)


@respx.mock
def test_full_crawl(pipeline, session):
    mock_sources()
    runs = pipeline.run_due()
    assert {r.status for r in runs} <= {"ok", "partial"}
    assert len(runs) == 4  # sólo las fuentes tier-1 activas con conector
    assert session.query(Call).count() == 5 + 2 + 2 + 1
    # Evidencia documental guardada (PDF real descargado y con texto extraído)
    doc = session.query(RawDocument).one()
    assert doc.pages == 28 and "145.000" in doc.text_extracted
    eibt = session.query(Call).filter_by(external_id="944325").one()
    assert eibt.record["total_budget_eur"]["value"] == 135000  # el dato API verificado prevalece sobre el PDF
    assert eibt.record["total_budget_eur"]["status"] == "verified"
    # Duplicados BDNS de la misma resolución agrupados
    assert session.query(Call).filter_by(external_id="944322").one().duplicate_of_id == eibt.id
    # El estado se recalcula con fechas: "open" según la API pero vencida
    ncc = session.query(Call).filter(Call.title.like("Enhancing the Cybersecurity%")).one()
    assert ncc.status == "closed" and ncc.score <= 10
    # Todas las oportunidades tienen puntuación, elegibilidad y recomendación
    for c in session.query(Call):
        assert c.score is not None and c.eligibility_verdict and c.score_detail["recommendation"]
    # Segunda pasada: nada nuevo (caché + versionado por hash)
    for s in session.query(Source):
        s.last_checked_at = None
    session.commit()
    runs2 = pipeline.run_due()
    assert sum(r.items_new for r in runs2) == 0 and sum(r.items_updated for r in runs2) == 0


@respx.mock
def test_source_failure_is_recorded(pipeline, session):
    respx.post(EU).mock(return_value=httpx.Response(503))
    src = session.query(Source).filter_by(key="eu_ft").one()
    run = pipeline.run_source(src)
    assert run.status == "partial" and run.errors  # el error de página queda registrado
    assert session.query(CrawlRun).count() == 1


@respx.mock
def test_api_and_feedback(pipeline, session, monkeypatch):
    mock_sources()
    pipeline.run_due()
    session.commit()
    from funding_radar import db as dbmod
    from funding_radar.api.main import app

    def override():
        yield session
        session.commit()
    app.dependency_overrides[dbmod.get_session] = override
    client = TestClient(app)
    assert client.get("/health").json() == {"status": "ok"}
    res = client.get("/opportunities").json()
    scores = [i["score"] for i in res["items"]]
    assert scores == sorted(scores, reverse=True)
    assert all(i["duplicate_of_id"] is None for i in res["items"])
    assert client.get("/opportunities", params={"include_duplicates": True}).json()["total"] > res["total"]
    assert all(i["funding_type"] == "grant" for i in client.get("/opportunities", params={"funding_type": "grant"}).json()["items"])
    lead = client.get("/opportunities", params={"q": "SECURE"}).json()["items"][0]
    detail = client.get(f"/opportunities/{lead['id']}").json()
    assert detail["lead_only"] is True and detail["record"]["individual_max_eur"]["status"] == "estimated"
    assert detail["source"]["reliability"] == "third_party"
    # Feedback: registra decisión, cambia estado y aplica ajuste acotado
    before = detail["score"]
    r = client.post(f"/opportunities/{lead['id']}/feedback", json={"decision": "interested", "reasons": ["tech_fit"]})
    assert r.status_code == 200 and r.json()["user_status"] == "interested"
    assert r.json()["score"] >= before
    assert client.get("/preferences").json()
    # Activar una fuente candidata exige conector y revisión de condiciones de uso
    assert client.patch("/sources/cdti", params={"status": "active"}).status_code == 422
    # Configuración editable con recálculo
    cfg = client.patch("/config/scoring", json={"weights": {"tech_fit": 40}}).json()
    assert cfg["weights"]["tech_fit"] == 40
    app.dependency_overrides.clear()


def test_notifications_and_digest(session, settings, tmp_path):
    from funding_radar.models import Source as S
    from funding_radar.notify.engine import (
        Dispatcher,
        build_digest,
        dispatch_pending,
        enqueue,
        send_weekly_digest,
    )

    s = S(key="x", name="x", base_url="https://x", method="api")
    session.add(s)
    session.flush()
    c = Call(source_id=s.id, external_id="1", title="Ayudas IA", source_url="https://x/1", record={}, content_hash="h",
             fingerprint="f", score=88, priority="high", status="open", deadline=date(2026, 12, 20),
             score_detail={"recommendation": "Preparar solicitud"})
    session.add(c)
    session.flush()
    assert enqueue(session, "new_high", f"new_high:{c.id}", {"title": c.title, "score": 88}, c.id)
    assert enqueue(session, "new_high", f"new_high:{c.id}", {"title": c.title}, c.id) is None  # idempotente
    d = Dispatcher(settings)
    assert d.channels() == ["file"]
    assert dispatch_pending(session, d) == 1
    digest = build_digest(session, TODAY)
    assert digest["top"][0]["title"] == "Ayudas IA"
    assert send_weekly_digest(session, d, TODAY)
    files = list((settings.data_dir / "notifications").glob("*.html"))
    assert len(files) == 2 and any("resumen semanal" in f.read_text() for f in files)
    assert session.query(Notification).filter_by(status="sent").count() == 2


def test_deadline_alerts(session):
    from funding_radar.notify.engine import enqueue_deadline_alerts

    s = Source(key="x", name="x", base_url="https://x", method="api")
    session.add(s)
    session.flush()
    session.add(Call(source_id=s.id, external_id="1", title="T", source_url="u", record={}, content_hash="h",
                     fingerprint="f", user_status="interested", deadline=date(2026, 12, 2)))
    session.flush()
    assert enqueue_deadline_alerts(session, (7,), TODAY) == 1
    assert enqueue_deadline_alerts(session, (7,), TODAY) == 0


def test_discovery_from_calls_and_search(session):
    from funding_radar.discovery.source_discovery import (
        SearchProvider,
        SearchResult,
        discover_by_search,
        discover_from_calls,
    )

    s = Source(key="x", name="x", base_url="https://known.org", method="api")
    session.add(s)
    session.flush()
    session.add(Call(source_id=s.id, external_id="1", title="SECURE open call", source_url="u", record={},
                     content_hash="h", fingerprint="f", official_url="https://www.secure4sme.eu/open-call"))
    session.flush()
    found = discover_from_calls(session)
    assert [f.key for f in found] == ["secure4sme_eu"] and found[0].status == "candidate"

    class Fake(SearchProvider):
        def search(self, query, lang, count=10):
            return [SearchResult("https://newproject.eu/open-call", "Open call for SMEs – cascade funding",
                                 "Financial support to third parties", query, lang),
                    SearchResult("https://www.linkedin.com/x", "open call", "grant", query, lang),
                    SearchResult("https://blog.example/cooking", "Recipes", "pasta", query, lang)]
    found = discover_by_search(session, Fake(), 2026)
    assert [f.key for f in found] == ["newproject_eu"]
    assert found[0].discovery_evidence["query"]


def test_scheduler_builds():
    from funding_radar.scheduler import build_scheduler

    jobs = {j.id for j in build_scheduler().get_jobs()}
    assert jobs == {"crawl", "rescore", "deadlines", "digest", "discover"}
