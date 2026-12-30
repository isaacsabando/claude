"""Líneas permanentes del CDTI, filtro de abiertas, fichas curadas y tipos de cliente."""
from datetime import date

from test_eligibility_scoring import make

from funding_radar.clients.matcher import subcontracting_evidence, sync_segments
from funding_radar.connectors.base import SourceSpec
from funding_radar.connectors.bdns import BDNSConnector, edition_key, is_open_line
from funding_radar.connectors.curated import CuratedConnector
from funding_radar.eligibility.checker import check_eligibility
from funding_radar.models import ClientProfile
from funding_radar.schemas import EligibilityVerdict, RawCall
from funding_radar.scoring.scorer import CallStatus, compute_status

TODAY = date(2026, 12, 30)
DIRECT = "Concesión directa - instrumental"


def test_open_line_vs_nominative():
    assert is_open_line({"abierto": True, "tipoConvocatoria": DIRECT,
                         "descripcion": "AYUDAS DEL CDTI PARA LA FINANCIACIÓN DE PROYECTOS DE I+D (2026)"})
    assert not is_open_line({"abierto": True, "tipoConvocatoria": DIRECT,
                             "descripcion": "Aportación al CSIC para trabajos del INIA"})
    assert not is_open_line({"abierto": True, "tipoConvocatoria": DIRECT,
                             "descripcion": "Subvención nominativa a la Fundación X"})
    assert not is_open_line({"abierto": False, "tipoConvocatoria": DIRECT, "descripcion": "Ayudas del CDTI"})


def test_editions_share_key():
    a = edition_key("Ayudas del Centro para el Desarrollo Tecnologico Industrial, E.P.E. para la financiacion de "
                    "proyectos de I+D (2021)")
    b = edition_key("AYUDAS DEL CENTRO PARA EL DESARROLLO TECNOLÓGICO Y LA INNOVACIÓN, E.P.E. PARA LA FINANCIACIÓN "
                    "DE PROYECTOS DE I+D (2026)")
    from rapidfuzz import fuzz
    assert fuzz.token_sort_ratio(a, b) >= 92


def test_still_open():
    f = BDNSConnector._still_open
    cfg = {"open_lines_max_age_days": 400}
    assert f({"fechaRecepcion": "2026-01-15", "abierto": True}, TODAY, cfg)
    assert not f({"fechaRecepcion": "2024-03-07", "abierto": True}, TODAY, cfg)  # edición antigua
    assert f({"fechaRecepcion": "2026-01-26", "fechaFinSolicitud": "2028-04-01"}, TODAY, cfg)
    assert not f({"fechaRecepcion": "2026-01-26", "fechaFinSolicitud": "2026-06-01"}, TODAY, cfg)
    assert f({"fechaRecepcion": "2026-09-22", "textFin": "31 de diciembre de 2026 a las 14:00"}, TODAY, cfg)
    assert f({"fechaRecepcion": "2026-12-23", "textFin": "Tres meses, a contar desde la fecha de inicio"}, TODAY, cfg)
    assert not f({"fechaRecepcion": "2026-03-01", "textFin": "Un mes desde la publicación"}, TODAY, cfg)


def test_permanent_line_is_open_and_not_rejected(company):
    det = {"codigoBDNS": "881647", "abierto": True, "tipoConvocatoria": DIRECT, "fechaRecepcion": "2026-01-15",
           "descripcion": "AYUDAS DEL CDTI PARA LA FINANCIACIÓN DE PROYECTOS DE I+D (2026)", "presupuestoTotal": 1}
    conn = BDNSConnector(SourceSpec(key="bdns_cdti", base_url="https://x"), None)
    raw = RawCall(source_key="bdns_cdti", external_id="881647", url="https://x/881647", title=det["descripcion"],
                  payload={"search": {"numeroConvocatoria": "881647", "descripcion": det["descripcion"]}, "detail": det},
                  fetched_at="2026-12-30T00:00:00Z")
    rec = conn.normalize(raw)
    assert rec.is_rolling and compute_status(rec, TODAY) == CallStatus.OPEN
    elig = check_eligibility(rec, company, TODAY)
    oc = next(c for c in elig.checks if c.code == "open_competition")
    assert oc.result == "pass"
    assert elig.verdict != EligibilityVerdict.NOT_ELIGIBLE or any(
        c.result == "fail" and c.code != "open_competition" for c in elig.checks)


def test_nominative_direct_still_fails(company):
    rec = make(requirements=["Tipo de convocatoria: Concesión directa - canónica (concesión directa)"])
    oc = next(c for c in check_eligibility(rec, company, TODAY).checks if c.code == "open_competition")
    assert oc.result == "fail"


def test_curated_entries_are_leads(tmp_path):
    (tmp_path / "c.yaml").write_text(
        "calls:\n  - id: x1\n    title: Mi Primer Proyecto\n    url: https://www.cdti.es/x\n    funding_type: loan\n"
        "    open_date: 2027-01-16\n    deadline: 2027-06-30\n    source_note: dato aportado\n", encoding="utf-8")
    conn = CuratedConnector(SourceSpec(key="curated", base_url="x", config={"file": str(tmp_path / "c.yaml")}), None)
    rec = conn.normalize(next(conn.fetch()))
    assert rec.lead_only and rec.deadline.status == "estimated"
    assert compute_status(rec, TODAY) == CallStatus.FORTHCOMING


def test_segments_sync_and_subcontracting(session):
    n = sync_segments(session)
    assert n >= 3
    keys = {c.key for c in session.query(ClientProfile)}
    assert "seg-industria-cantabria" in keys
    assert subcontracting_evidence({"title": "Ayudas", "requirements": ["Gastos de subcontratación externa"]},
                                   ["subcontrat"]) == "subcontrat"
    assert subcontracting_evidence({"title": "Ayudas"}, ["subcontrat"]) is None


def test_pdf_deadline_ignored_for_permanent_lines():
    from funding_radar.analyzer.document_analyzer import DocumentAnalyzer
    from funding_radar.schemas import Evidence, Fact

    rec = make(deadline=Fact.unknown())
    rec.is_rolling = True
    DocumentAnalyzer._set(rec, "deadline", Fact.estimated(date(2010, 12, 21), Evidence(source_url="https://x")))
    assert not rec.deadline.known


def test_direct_with_end_date_is_not_permanent():
    assert not is_open_line({"abierto": True, "tipoConvocatoria": DIRECT, "descripcion": "Ayudas a pymes",
                             "fechaFinSolicitud": "2027-03-01"})
    assert not is_open_line({"abierto": True, "tipoConvocatoria": DIRECT, "descripcion": "Ayudas a pymes",
                             "textFin": "31 de marzo de 2027"})


def test_private_challenges_file_loads():
    from funding_radar.connectors.curated import load_curated
    from funding_radar.settings import get_settings

    items = load_curated(get_settings().config_dir / "curated_challenges.yaml")
    assert any(i["id"] == "xtela-2026-4a-edicion" for i in items)
    conn = CuratedConnector(SourceSpec(key="retos_privados", base_url="x",
                                       config={"file": "curated_challenges.yaml"}), None)
    recs = [conn.normalize(r) for r in conn.fetch()]
    assert all(r.lead_only and r.official_url.known for r in recs)
    # sin convocatoria 2027 publicada no se inventan fechas
    assert all(r.deadline.known or r.external_id.startswith("xtela") is False for r in recs)
    assert all(not r.deadline.known for r in recs if not r.external_id.startswith("xtela"))
