"""API REST de Funding Radar (FastAPI). Documentación interactiva en /docs."""
from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from funding_radar.clients.matcher import load_segments, match_client, subcontracting_evidence, sync_segments
from funding_radar.config_loader import load_config, save_override
from funding_radar.crawler.runner import Pipeline
from funding_radar.db import get_session
from funding_radar.feedback.engine import record_feedback
from funding_radar.models import (
    Call,
    CallVersion,
    ClientMatch,
    ClientProfile,
    CrawlRun,
    Feedback,
    PreferenceWeight,
    Source,
)
from funding_radar.schemas import ClientIn, FeedbackIn, SourceIn
from funding_radar.settings import get_settings

app = FastAPI(title="Funding Radar API", version="0.1.0",
              description="Descubrimiento, análisis y priorización de oportunidades de financiación.")


def auth(x_api_key: Annotated[str | None, Header()] = None) -> None:
    token = get_settings().api_token
    if token and x_api_key != token.get_secret_value():
        raise HTTPException(401, "API key inválida")


DB = Annotated[Session, Depends(get_session)]
deps = [Depends(auth)]


def call_summary(c: Call) -> dict[str, Any]:
    return {
        "id": c.id, "title": c.title, "score": c.score, "priority": c.priority, "status": c.status,
        "source_id": c.source_id, "external_id": c.external_id,
        "organism": c.organism, "programme": c.programme, "country": c.country, "funding_type": c.funding_type,
        "category": c.category, "open_date": c.open_date, "deadline": c.deadline,
        "total_budget_eur": c.total_budget_eur, "individual_max_eur": c.individual_max_eur,
        "annual_individual_eur": c.annual_individual_eur, "participation": c.participation,
        "admin_complexity": c.admin_complexity, "eligibility": c.eligibility_verdict, "lead_only": c.lead_only,
        "official_url": c.official_url, "source_url": c.source_url, "user_status": c.user_status,
        "first_seen_at": c.first_seen_at, "last_changed_at": c.last_changed_at, "version": c.current_version,
        "duplicate_of_id": c.duplicate_of_id,
        "is_rolling": bool((c.record or {}).get("is_rolling")),
        "deadline_text": (c.record or {}).get("deadline_text"),
        "summary": ((c.record or {}).get("summary") or "")[:600] or None,
        "data_confidence": (c.score_detail or {}).get("data_confidence"),
        "recommendation": (c.score_detail or {}).get("recommendation"),
    }


@app.get("/health")
def health(db: DB) -> dict:
    db.execute(select(1))
    return {"status": "ok"}


@app.get("/opportunities", dependencies=deps)
def list_opportunities(
    db: DB,
    q: str | None = None,
    min_score: float | None = None,
    min_amount: float | None = Query(None, description="Importe individual anual mínimo (€)"),
    max_amount: float | None = None,
    funding_type: list[str] | None = Query(None),
    category: list[str] | None = Query(None),
    country: list[str] | None = Query(None),
    organism: str | None = None,
    complexity: list[str] | None = Query(None),
    status: list[str] | None = Query(None, description="open, forthcoming, closed, unknown"),
    eligibility: list[str] | None = Query(None),
    deadline_from: date | None = None,
    deadline_to: date | None = None,
    user_status: list[str] | None = Query(None),
    include_duplicates: bool = False,
    include_unknown_amount: bool = True,
    limit: int = Query(100, le=1000),
    offset: int = 0,
) -> dict:
    stmt = select(Call)
    if not include_duplicates:
        stmt = stmt.where(Call.duplicate_of_id.is_(None))
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(Call.title.ilike(like), Call.organism.ilike(like), Call.programme.ilike(like)))
    if min_score is not None:
        stmt = stmt.where(Call.score >= min_score)
    if min_amount is not None or max_amount is not None:
        cond = []
        if min_amount is not None:
            cond.append(Call.annual_individual_eur >= min_amount)
        if max_amount is not None:
            cond.append(Call.annual_individual_eur <= max_amount)
        amount_cond = and_(*cond)
        stmt = stmt.where(or_(amount_cond, Call.annual_individual_eur.is_(None)) if include_unknown_amount else amount_cond)
    for col, vals in ((Call.funding_type, funding_type), (Call.category, category), (Call.country, country),
                      (Call.admin_complexity, complexity), (Call.status, status),
                      (Call.eligibility_verdict, eligibility), (Call.user_status, user_status)):
        if vals:
            stmt = stmt.where(col.in_(vals))
    if organism:
        stmt = stmt.where(Call.organism.ilike(f"%{organism}%"))
    if deadline_from:
        stmt = stmt.where(Call.deadline >= deadline_from)
    if deadline_to:
        stmt = stmt.where(Call.deadline <= deadline_to)
    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    rows = db.execute(stmt.order_by(Call.score.desc().nullslast(), Call.deadline.asc().nullslast())
                      .limit(limit).offset(offset)).scalars().all()
    return {"total": total, "items": [call_summary(c) for c in rows]}


@app.get("/opportunities/{call_id}", dependencies=deps)
def get_opportunity(call_id: int, db: DB) -> dict:
    c = db.get(Call, call_id)
    if not c:
        raise HTTPException(404, "No encontrada")
    versions = db.execute(select(CallVersion).where(CallVersion.call_id == c.id).order_by(CallVersion.version)).scalars()
    dups = db.execute(select(Call).where(Call.duplicate_of_id == c.id)).scalars().all()
    fbs = db.execute(select(Feedback).where(Feedback.call_id == c.id).order_by(Feedback.created_at)).scalars().all()
    src = db.get(Source, c.source_id)
    return {
        **call_summary(c),
        "source": {"key": src.key, "name": src.name, "reliability": src.reliability, "terms_url": src.terms_url} if src else None,
        "record": c.record, "eligibility_detail": c.eligibility, "score_detail": c.score_detail,
        "versions": [{"version": v.version, "captured_at": v.captured_at, "changes": v.changes} for v in versions],
        "duplicates": [call_summary(d) for d in dups],
        "feedback": [{"decision": f.decision, "reasons": f.reasons, "comment": f.comment, "user": f.user,
                      "created_at": f.created_at} for f in fbs],
    }


@app.post("/opportunities/{call_id}/feedback", dependencies=deps)
def post_feedback(call_id: int, fb: FeedbackIn, db: DB) -> dict:
    c = db.get(Call, call_id)
    if not c:
        raise HTTPException(404, "No encontrada")
    company = load_config("company", db)
    scoring = load_config("scoring", db)
    record_feedback(db, c, fb, company, float(scoring.get("feedback", {}).get("learning_rate", 1.0)))
    Pipeline(db).evaluate(c)
    return {"ok": True, "score": c.score, "user_status": c.user_status}


@app.get("/sources", dependencies=deps)
def list_sources(db: DB, status: str | None = None) -> list[dict]:
    stmt = select(Source).order_by(Source.tier, Source.key)
    if status:
        stmt = stmt.where(Source.status == status)
    return [{"key": s.key, "name": s.name, "base_url": s.base_url, "method": s.method, "connector": s.connector,
             "reliability": s.reliability, "jurisdiction": s.jurisdiction, "tier": s.tier, "status": s.status,
             "check_every_hours": s.check_every_hours, "last_checked_at": s.last_checked_at,
             "last_success_at": s.last_success_at, "consecutive_failures": s.consecutive_failures,
             "last_error": s.last_error, "terms_url": s.terms_url, "terms_reviewed": s.terms_reviewed,
             "discovered_by": s.discovered_by, "relevance_score": s.relevance_score,
             "discovery_evidence": s.discovery_evidence, "notes": s.notes} for s in db.execute(stmt).scalars()]


@app.post("/sources", dependencies=deps)
def create_source(body: SourceIn, db: DB) -> dict:
    if db.execute(select(Source).where(Source.key == body.key)).scalar_one_or_none():
        raise HTTPException(409, "Ya existe")
    s = Source(**{**body.model_dump(mode="json"), "base_url": str(body.base_url)}, discovered_by="manual")
    db.add(s)
    return {"ok": True}


@app.patch("/sources/{key}", dependencies=deps)
def update_source(key: str, db: DB, status: str | None = None, check_every_hours: int | None = None,
                  terms_reviewed: bool | None = None, notes: str | None = None) -> dict:
    s = db.execute(select(Source).where(Source.key == key)).scalar_one_or_none()
    if not s:
        raise HTTPException(404, "No encontrada")
    if status:
        if status not in ("active", "candidate", "paused", "rejected", "error"):
            raise HTTPException(422, "Estado no válido")
        if status == "active" and not s.connector:
            raise HTTPException(422, "No hay conector implementado para esta fuente")
        if status == "active" and not (s.terms_reviewed or terms_reviewed):
            raise HTTPException(422, "Revise y marque las condiciones de uso (terms_reviewed=true) antes de activar")
        s.status = status
        if status == "active":
            s.consecutive_failures = 0
    if check_every_hours:
        s.check_every_hours = check_every_hours
    if terms_reviewed is not None:
        s.terms_reviewed = terms_reviewed
    if notes is not None:
        s.notes = notes
    return {"ok": True}


@app.get("/runs", dependencies=deps)
def list_runs(db: DB, limit: int = 50) -> list[dict]:
    rows = db.execute(select(CrawlRun, Source.key).join(Source, Source.id == CrawlRun.source_id)
                      .order_by(CrawlRun.started_at.desc()).limit(limit)).all()
    return [{"id": r.id, "source": key, "started_at": r.started_at, "finished_at": r.finished_at, "status": r.status,
             "seen": r.items_seen, "new": r.items_new, "updated": r.items_updated, "errors": r.errors[:20]}
            for r, key in rows]


@app.get("/config/{name}", dependencies=deps)
def get_config(name: str, db: DB) -> dict:
    if name not in ("company", "scoring", "sources"):
        raise HTTPException(404, "Configuración desconocida")
    return load_config(name, db)


@app.patch("/config/{name}", dependencies=deps)
def patch_config(name: str, body: dict, db: DB, rescore: bool = True) -> dict:
    try:
        cfg = save_override(db, name, body)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    if rescore:
        db.commit()
        Pipeline(db).rescore_all()
    return cfg


@app.get("/preferences", dependencies=deps)
def preferences(db: DB) -> list[dict]:
    return [{"key": p.key, "delta": p.delta, "observations": p.observations}
            for p in db.execute(select(PreferenceWeight).order_by(PreferenceWeight.delta.desc())).scalars()]


@app.get("/stats", dependencies=deps)
def stats(db: DB) -> dict:
    by = lambda col: dict(db.execute(select(col, func.count()).where(Call.duplicate_of_id.is_(None))
                                     .group_by(col)).all())
    return {"by_status": by(Call.status), "by_priority": by(Call.priority), "by_funding_type": by(Call.funding_type),
            "by_category": by(Call.category), "total": db.execute(select(func.count(Call.id))).scalar_one()}


# --------------------------------------------------------------------------------------- clientes
def _client_out(c: ClientProfile, n_matches: int | None = None) -> dict:
    return {**(c.profile or {}), "key": c.key, "name": c.name, "active": c.active, "notes": c.notes,
            "matched_at": c.matched_at, "updated_at": c.updated_at, "matches": n_matches}


def _get_client(db: Session, key: str) -> ClientProfile:
    c = db.execute(select(ClientProfile).where(ClientProfile.key == key)).scalar_one_or_none()
    if c is None:
        raise HTTPException(404, "Cliente no encontrado")
    return c


@app.get("/clients", dependencies=deps)
def list_clients(db: DB) -> list[dict]:
    counts = dict(db.execute(select(ClientMatch.client_id, func.count()).where(ClientMatch.eligibility_verdict != "not_eligible")
                             .group_by(ClientMatch.client_id)).all())
    return [_client_out(c, counts.get(c.id, 0))
            for c in db.execute(select(ClientProfile).order_by(ClientProfile.name)).scalars()]


@app.put("/clients/{key}", dependencies=deps)
def upsert_client(key: str, body: ClientIn, db: DB) -> dict:
    """Crea o actualiza un cliente y recalcula a qué ayudas vigentes puede optar."""
    if body.key != key:
        raise HTTPException(422, "La clave de la URL y la del cuerpo no coinciden")
    if key.startswith("seg-"):
        raise HTTPException(422, "El prefijo «seg-» está reservado a los tipos de cliente (config/client_segments.yaml)")
    c = db.execute(select(ClientProfile).where(ClientProfile.key == key)).scalar_one_or_none()
    if c is None:
        c = ClientProfile(key=key, name=body.name)
        db.add(c)
    c.name, c.active, c.notes = body.name, body.active, body.notes
    c.profile = body.model_dump(mode="json", exclude={"key", "name", "active", "notes"})
    c.updated_at = datetime.now(UTC)
    db.flush()
    n = match_client(db, c) if c.active else 0
    return _client_out(c, n)


@app.delete("/clients/{key}", dependencies=deps)
def delete_client(key: str, db: DB) -> dict:
    db.delete(_get_client(db, key))
    return {"deleted": key}


@app.get("/clients/{key}/matches", dependencies=deps)
def client_matches(key: str, db: DB, min_score: float = 0, include_not_eligible: bool = False,
                   limit: int = Query(200, le=1000)) -> dict:
    c = _get_client(db, key)
    stmt = (select(ClientMatch, Call).join(Call, Call.id == ClientMatch.call_id)
            .where(ClientMatch.client_id == c.id, ClientMatch.score >= min_score))
    if not include_not_eligible:
        stmt = stmt.where(ClientMatch.eligibility_verdict != "not_eligible")
    rows = db.execute(stmt.order_by(ClientMatch.score.desc()).limit(limit)).all()
    sub_terms = load_segments().get("subcontracting_terms") or []
    items = []
    for m, call in rows:
        summ = call_summary(call)
        summ["subcontracting"] = subcontracting_evidence(call.record or {}, sub_terms)
        summ.update({"score": m.score, "priority": m.priority, "eligibility": m.eligibility_verdict,
                     "recommendation": m.recommendation,
                     "checks": [ch for ch in (m.eligibility or {}).get("checks", []) if ch.get("result") != "pass"]})
        items.append(summ)
    return {"client": _client_out(c), "total": len(items), "items": items}


@app.get("/segments", dependencies=deps)
def list_segments(db: DB) -> dict:
    """Tipos de cliente (config/client_segments.yaml) con cuántas ayudas vigentes encajan con cada uno."""
    data = load_segments()
    counts = dict(db.execute(select(ClientMatch.client_id, func.count()).where(ClientMatch.eligibility_verdict != "not_eligible")
                             .group_by(ClientMatch.client_id)).all())
    profiles = {c.key: c for c in db.execute(select(ClientProfile).where(ClientProfile.key.like("seg-%"))).scalars()}
    segs = []
    for seg in data.get("segments") or []:
        c = profiles.get(seg["key"])
        segs.append({**seg, "matches": counts.get(c.id, 0) if c else 0,
                     "matched_at": c.matched_at if c else None, "synced": c is not None})
    return {"artisca_services": data.get("artisca_services"), "segments": segs}


@app.post("/segments/sync", dependencies=deps)
def sync_segments_endpoint(db: DB) -> dict:
    """Registra los tipos de cliente y recalcula su encaje con las ayudas vigentes."""
    n = sync_segments(db)
    out = {}
    for c in db.execute(select(ClientProfile).where(ClientProfile.key.like("seg-%"),
                                                    ClientProfile.active.is_(True))).scalars().all():
        out[c.key] = match_client(db, c)
    return {"segments": n, "matches": out}


@app.post("/clients/{key}/rematch", dependencies=deps)
def rematch_client(key: str, db: DB) -> dict:
    c = _get_client(db, key)
    return _client_out(c, match_client(db, c))
