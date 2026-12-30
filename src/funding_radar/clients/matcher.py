"""Cruza las convocatorias vigentes con el perfil de cada cliente.

Reutiliza el mismo Eligibility Checker y Opportunity Scorer que se usan para la empresa: el perfil del cliente
se construye sobre company_profile.yaml (reglas de exclusión y capacidad) sustituyendo sus datos propios
(región, tamaño, temas de interés). El feedback aprendido es de la empresa, así que no se aplica a clientes.
"""
from __future__ import annotations

import copy
import logging
from datetime import UTC, date, datetime

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from funding_radar.config_loader import load_config
from funding_radar.eligibility.checker import check_eligibility
from funding_radar.models import Call, ClientMatch, ClientProfile
from funding_radar.schemas import CallRecord, ClientIn
from funding_radar.scoring.scorer import compute_status, score_call

log = logging.getLogger(__name__)
LIVE_STATUSES = ("open", "forthcoming", "unknown")
BATCH = 200
# Tras evaluar, sólo se guardan las que tienen algún encaje (se descartan las no elegibles con nota muy baja)
MIN_SCORE_TO_KEEP = 20.0


def build_profile(base: dict, client: ClientIn) -> dict:
    """Perfil con la misma forma que company_profile.yaml, a partir de los datos del cliente."""
    prof = copy.deepcopy(base)
    comp = prof.setdefault("company", {})
    comp.update({
        "name": client.name, "region_nuts2": client.region_nuts2, "region_name": client.region_name,
        "additional_regions_nuts2": client.additional_regions_nuts2, "employees": client.employees,
        "annual_turnover_eur": client.annual_turnover_eur, "sme_category": client.sme_category,
        "is_startup": client.is_startup, "founded_year": client.founded_year, "has_rd_department": False,
        "certifications": [], "minimis_received_last_3y_eur": None,
    })
    terms = list(client.keywords) + ([client.sector] if client.sector else [])
    tp = prof.setdefault("technology_profile", {})
    tp["primary"] = [{"term": t, "weight": 1.0} for t in terms]
    tp["secondary"] = [{"term": "pyme", "weight": 0.3}, {"term": "autónomo", "weight": 0.3}] if client.is_self_employed \
        else [{"term": "pyme", "weight": 0.3}]
    tp["excluded"] = list(client.excluded)
    cap = prof.setdefault("capacity", {})
    cap["accepts_consortium_lead"] = False
    return prof


def client_in(c: ClientProfile) -> ClientIn:
    return ClientIn.model_validate({**(c.profile or {}), "key": c.key, "name": c.name, "active": c.active,
                                    "notes": c.notes})


def match_client(session: Session, client: ClientProfile, today: date | None = None,
                 base: dict | None = None, scoring: dict | None = None) -> int:
    """Recalcula las coincidencias de un cliente con todas las convocatorias vigentes. Devuelve cuántas guarda."""
    base = base or load_config("company", session)
    scoring = scoring or load_config("scoring", session)
    prof = build_profile(base, client_in(client))
    session.execute(delete(ClientMatch).where(ClientMatch.client_id == client.id))
    ids = list(session.execute(select(Call.id).where(Call.duplicate_of_id.is_(None), Call.status.in_(LIVE_STATUSES))
                               .order_by(Call.id)).scalars())
    kept = 0
    now = datetime.now(UTC)
    for i in range(0, len(ids), BATCH):
        rows = session.execute(select(Call.id, Call.record).where(Call.id.in_(ids[i:i + BATCH]))).all()
        for call_id, record in rows:
            rec = CallRecord.model_validate(record)
            if compute_status(rec, today).value == "closed":
                continue
            elig = check_eligibility(rec, prof, today)
            sc = score_call(rec, elig, scoring, prof, (0.0, []), today)
            if sc.score < MIN_SCORE_TO_KEEP and elig.verdict.value == "not_eligible":
                continue
            session.add(ClientMatch(client_id=client.id, call_id=call_id, score=sc.score, priority=sc.priority,
                                    eligibility_verdict=elig.verdict.value, eligibility=elig.model_dump(mode="json"),
                                    recommendation=sc.recommendation, computed_at=now))
            kept += 1
        session.flush()
    client.matched_at = now
    session.flush()
    return kept


def match_all_clients(session: Session, today: date | None = None) -> dict[str, int]:
    sync_segments(session)
    base = load_config("company", session)
    scoring = load_config("scoring", session)
    out: dict[str, int] = {}
    for c in session.execute(select(ClientProfile).where(ClientProfile.active.is_(True))
                             .order_by(ClientProfile.key)).scalars().all():
        out[c.key] = match_client(session, c, today, base, scoring)
        session.commit()
        log.info("Cliente %s: %d convocatorias con encaje", c.key, out[c.key])
    return out


# --------------------------------------------------------------------------- segmentos (tipos de cliente)
SEGMENT_FIELDS = ("key", "name", "region_nuts2", "region_name", "province_nuts3", "additional_regions_nuts2",
                  "employees", "sme_category", "is_startup", "sector", "keywords", "excluded")


def load_segments() -> dict:
    from funding_radar.config_loader import load_yaml

    try:
        return load_yaml("client_segments") or {}
    except FileNotFoundError:
        return {}


def sync_segments(session: Session) -> int:
    """Registra/actualiza los tipos de cliente de config/client_segments.yaml como perfiles (clave «seg-…»)."""
    data = load_segments()
    keys = set()
    for seg in data.get("segments") or []:
        body = ClientIn.model_validate({k: seg[k] for k in SEGMENT_FIELDS if k in seg})
        keys.add(body.key)
        c = session.execute(select(ClientProfile).where(ClientProfile.key == body.key)).scalar_one_or_none()
        if c is None:
            c = ClientProfile(key=body.key, name=body.name)
            session.add(c)
        c.name, c.active, c.notes = body.name, True, seg.get("why")
        c.profile = body.model_dump(mode="json", exclude={"key", "name", "active", "notes"})
    for c in session.execute(select(ClientProfile).where(ClientProfile.key.like("seg-%"))).scalars():
        if c.key not in keys:
            c.active = False
    session.flush()
    return len(keys)


def subcontracting_evidence(record: dict, terms: list[str]) -> str | None:
    """Primer término de subcontratación / servicios externos que aparece en los datos de la convocatoria."""
    from funding_radar.analyzer.textutils import normalize

    blob = normalize(" ".join([record.get("title") or "", record.get("summary") or "",
                               " ".join(record.get("requirements") or []),
                               str((record.get("justification_notes") or {}).get("value") or "")]))
    for t in terms:
        if normalize(t) in blob:
            return t
    return None
