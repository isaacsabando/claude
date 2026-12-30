"""Perfiles de cliente: a qué ayudas vigentes puede optar cada cliente."""
from datetime import date

import pytest
from fastapi.testclient import TestClient
from test_eligibility_scoring import EV, make

from funding_radar.clients.matcher import build_profile, match_all_clients, match_client
from funding_radar.eligibility.checker import check_eligibility
from funding_radar.models import Call, ClientMatch, ClientProfile, Source
from funding_radar.schemas import ClientIn, Fact

TODAY = date(2026, 11, 25)


def add_call(session, ext: str, regions: list[str], title: str = "Ayudas a la digitalización de pymes") -> Call:
    src = session.query(Source).filter_by(key="t").one_or_none()
    if src is None:
        src = Source(key="t", name="t", base_url="https://x", method="api")
        session.add(src)
        session.flush()
    rec = make(title=title, external_id=ext, regions=Fact.verified(regions, EV))
    call = Call(source_id=src.id, external_id=ext, title=title, source_url="https://x/" + ext, status="open",
                record=rec.model_dump(mode="json"), content_hash=ext, fingerprint=ext)
    session.add(call)
    session.flush()
    return call


def client(session, key: str, region: str, **kw) -> ClientProfile:
    body = ClientIn(key=key, name=key.title(), region_nuts2=region, keywords=["digitalización"], **kw)
    c = ClientProfile(key=key, name=body.name, profile=body.model_dump(mode="json", exclude={"key", "name", "active", "notes"}))
    session.add(c)
    session.flush()
    return c


def test_build_profile_uses_client_data(company):
    prof = build_profile(company, ClientIn(key="taller", name="Taller", region_nuts2="ES12", sme_category="micro",
                                           sector="mecanizado", keywords=["eficiencia energética"], excluded=["turismo"]))
    assert prof["company"]["region_nuts2"] == "ES12" and prof["company"]["sme_category"] == "micro"
    assert [t["term"] for t in prof["technology_profile"]["primary"]] == ["eficiencia energética", "mecanizado"]
    assert prof["technology_profile"]["excluded"] == ["turismo"]
    assert company["company"]["region_nuts2"] == "ES11"  # el perfil base no se modifica


def test_matches_depend_on_client_region(session, company):
    national = add_call(session, "n1", ["ES - ESPAÑA"])
    galicia = add_call(session, "g1", ["ES11 - GALICIA"])
    cant = client(session, "cantabrico", "ES13")
    gal = client(session, "gallego", "ES11")
    assert match_client(session, cant, TODAY, company) >= 1
    by_call = {m.call_id: m for m in session.query(ClientMatch).filter_by(client_id=cant.id)}
    assert by_call[national.id].eligibility_verdict != "not_eligible"
    assert galicia.id not in by_call or by_call[galicia.id].eligibility_verdict == "not_eligible"
    match_client(session, gal, TODAY, company)
    gal_calls = {m.call_id: m.eligibility_verdict for m in session.query(ClientMatch).filter_by(client_id=gal.id)}
    assert gal_calls[galicia.id] != "not_eligible" and gal_calls[national.id] != "not_eligible"
    # recalcular sustituye, no duplica
    n = session.query(ClientMatch).filter_by(client_id=gal.id).count()
    match_client(session, gal, TODAY, company)
    assert session.query(ClientMatch).filter_by(client_id=gal.id).count() == n


def test_closed_calls_and_inactive_clients_are_skipped(session, company, monkeypatch):
    add_call(session, "n1", ["ES - ESPAÑA"])
    client(session, "activo", "ES13")
    off = client(session, "inactivo", "ES13")
    off.active = False
    from funding_radar.config_loader import load_yaml

    monkeypatch.setattr("funding_radar.clients.matcher.load_config",
                        lambda name, s: company if name == "company" else load_yaml(name))
    assert {k for k in match_all_clients(session, TODAY) if not k.startswith("seg-")} == {"activo"}
    later = match_all_clients(session, date(2027, 3, 1))
    assert later["activo"] == 0 and "inactivo" not in later  # la convocatoria ya ha cerrado


def test_large_company_beneficiary_check(company):
    prof = build_profile(company, ClientIn(key="grande", name="Grande", region_nuts2="ES11", sme_category="large"))
    only_sme = make(beneficiary_types=Fact.verified(["PYME Y PERSONAS FÍSICAS QUE DESARROLLAN ACTIVIDAD ECONÓMICA"], EV))
    both = make(beneficiary_types=Fact.verified(["GRAN EMPRESA", "PYME Y PERSONAS FÍSICAS QUE DESARROLLAN ACTIVIDAD ECONÓMICA"], EV))
    chk = lambda rec: next(c for c in check_eligibility(rec, prof, TODAY).checks if c.code == "beneficiary_type").result.value
    assert chk(only_sme) == "fail" and chk(both) == "pass"


@pytest.fixture
def api(session):
    from funding_radar import db as dbmod
    from funding_radar.api.main import app

    def override():
        yield session
        session.commit()
    app.dependency_overrides[dbmod.get_session] = override
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_clients_api(session, api):
    add_call(session, "n1", ["ES - ESPAÑA"])
    session.commit()
    body = {"key": "talleres-perez", "name": "Talleres Pérez", "region_nuts2": "ES13", "sme_category": "micro",
            "keywords": ["digitalización", " "], "employees": 6}
    r = api.put("/clients/talleres-perez", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["matches"] >= 1 and r.json()["keywords"] == ["digitalización"]
    assert api.put("/clients/otro", json=body).status_code == 422
    assert api.put("/clients/x", json={**body, "key": "x", "region_nuts2": "Cantabria"}).status_code == 422
    assert [c["key"] for c in api.get("/clients").json()] == ["talleres-perez"]
    m = api.get("/clients/talleres-perez/matches").json()
    assert m["total"] >= 1 and m["items"][0]["title"] == "Ayudas a la digitalización de pymes"
    assert api.post("/clients/talleres-perez/rematch").status_code == 200
    assert api.delete("/clients/talleres-perez").json() == {"deleted": "talleres-perez"}
    assert api.get("/clients/talleres-perez/matches").status_code == 404


def test_segment_prefix_is_reserved(api):
    r = api.put("/clients/seg-x", json={"key": "seg-x", "name": "X", "region_nuts2": "ES13"})
    assert r.status_code == 422
