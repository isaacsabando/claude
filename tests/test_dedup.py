from datetime import date

from funding_radar.dedup.engine import DedupEngine, diff_records, title_key
from funding_radar.models import CallVersion, Source
from funding_radar.schemas import CallRecord, Evidence, Fact

EV = Evidence(source_url="https://x", quote="q")


def src(session, key="s1"):
    s = Source(key=key, name=key, base_url="https://x", method="api", status="active")
    session.add(s)
    session.flush()
    return s


def rec(ext="1", title="Programa EIBT de creación de empresas innovadoras", deadline=date(2027, 1, 10), **kw):
    r = CallRecord(source_key="s", external_id=ext, title=title, source_url="u")
    r.organism = Fact.verified("SODERCAN", EV)
    r.deadline = Fact.verified(deadline, EV)
    for k, v in kw.items():
        setattr(r, k, v)
    return r


def test_new_unchanged_updated_and_deadline_extension(session):
    s = src(session)
    eng = DedupEngine(session)
    call, outcome, _ = eng.upsert(s.id, rec(), {"raw": 1}, {"status": "open"})
    assert outcome == "new" and call.current_version == 1
    _, outcome, _ = eng.upsert(s.id, rec(), {"raw": 1}, {"status": "open"})
    assert outcome == "unchanged"
    call, outcome, changes = eng.upsert(s.id, rec(deadline=date(2027, 2, 10)), {"raw": 2}, {"status": "open"})
    assert outcome == "updated" and call.current_version == 2
    assert {"field": "deadline", "old": "2027-01-10", "new": "2027-02-10", "kind": "deadline_extended"} in changes
    versions = session.query(CallVersion).filter_by(call_id=call.id).order_by(CallVersion.version).all()
    assert [v.version for v in versions] == [1, 2] and versions[0].raw_payload == {"raw": 1}


def test_budget_and_document_changes_detected():
    old = rec().model_dump(mode="json")
    new = rec(total_budget_eur=Fact.verified(100.0, EV), documents=[{"id": 5}]).model_dump(mode="json")
    kinds = {c["kind"] for c in diff_records(old, new)}
    assert {"budget_changed", "documents_changed"} <= kinds


def test_bdns_split_lines_are_duplicates(session):
    """Caso real: la resolución EIBT aparece 3 veces en BDNS (una por régimen de minimis)."""
    s = src(session)
    eng = DedupEngine(session)
    base = "Resolución SOD/EIBT/24/26, de 24 de noviembre de 2026, convoca para 2026 la concesión de ayudas y premios " \
           "del Programa para la creación y escalado de empresas innovadoras de base tecnológica (EIBT)."
    a, *_ = eng.upsert(s.id, rec("944301", base + "REG (UE) 2023/2831 minimis, General."), None, {})
    b, *_ = eng.upsert(s.id, rec("944322", base + "REG (UE) 1408/2013 de minimis, Agrícola."), None, {})
    assert b.duplicate_of_id == a.id


def test_aggregator_lead_linked_to_official(session):
    official, hub = src(session, "eu_ft_cascade"), src(session, "cascade_hub")
    eng = DedupEngine(session)
    off = rec("46813", "Open Call #1", programme=Fact.verified("VALLEYS – Valleys project", EV),
              organism=Fact.verified("Consorcio VALLEYS (proyecto UE)", EV))
    o, *_ = eng.upsert(official.id, off, None, {})
    lead = rec("22900", "VALLEYS Open Call #1", lead_only=True, organism=Fact.unknown())
    h, *_ = eng.upsert(hub.id, lead, None, {})
    assert h.duplicate_of_id == o.id and o.duplicate_of_id is None


def test_distinct_calls_not_merged(session):
    s = src(session)
    eng = DedupEngine(session)
    a, *_ = eng.upsert(s.id, rec("1", "Ayudas a la digitalización de pymes industriales"), None, {})
    b, *_ = eng.upsert(s.id, rec("2", "Premios a la mejor tesis doctoral en ingeniería", deadline=date(2027, 5, 1),
                                  organism=Fact.verified("Universidad", EV)), None, {})
    assert a.duplicate_of_id is None and b.duplicate_of_id is None


def test_title_key_ignores_dates_and_stopwords():
    assert title_key("Resolución de 6 de noviembre de 2026 de la Presidencia del CDTI") == \
        title_key("Resolución de 9 de diciembre de 2026 de la Presidencia del CDTI")
