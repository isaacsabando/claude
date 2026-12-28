"""Feedback Engine: registra decisiones y aprende ajustes acotados de prioridad.

Cada decisión positiva/negativa mueve ligeramente los pesos de las características de la oportunidad
(organismo, categoría, modalidad, fuente, palabras clave del perfil). El impacto total en la puntuación
está acotado por `feedback.max_adjustment_points` en scoring.yaml, y es totalmente explicable.
"""
from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from funding_radar.analyzer.textutils import normalize
from funding_radar.models import Call, Feedback, PreferenceWeight
from funding_radar.schemas import FeedbackIn

POSITIVE = {"interested": 1.0, "applying": 1.5, "submitted": 1.5, "won": 2.0}
NEGATIVE = {"not_interested": -1.0, "discarded": -1.0, "lost": -0.3}
PER_KEY_LIMIT = 5.0
USER_STATUS = {"interested": "interested", "applying": "applying", "submitted": "submitted", "won": "won",
               "lost": "lost", "not_interested": "discarded", "discarded": "discarded"}


def feature_keys(call: Call, company: dict | None = None) -> list[str]:
    keys = [f"category:{call.category}", f"funding_type:{call.funding_type}"]
    if call.organism:
        keys.append(f"organism:{normalize(call.organism)[:120]}")
    if call.source_id:
        keys.append(f"source:{call.source_id}")
    if company:
        text = normalize(f"{call.title} {' '.join(call.keywords or [])}")
        for group in ("primary", "secondary"):
            for item in company.get("technology_profile", {}).get(group, []):
                term = item["term"] if isinstance(item, dict) else str(item)
                if len(term) > 4 and normalize(term) in text:
                    keys.append(f"keyword:{normalize(term)}")
    return keys


def record_feedback(session: Session, call: Call, fb: FeedbackIn, company: dict | None = None,
                    learning_rate: float = 1.0) -> Feedback:
    row = Feedback(call_id=call.id, decision=fb.decision, reasons=fb.reasons, comment=fb.comment, user=fb.user,
                   score_at_decision=call.score)
    session.add(row)
    call.user_status = USER_STATUS.get(fb.decision, call.user_status)
    signal = POSITIVE.get(fb.decision) or NEGATIVE.get(fb.decision) or 0.0
    # Motivos estructurales (p.ej. 'plazo', 'importe') no deben penalizar al organismo o la temática
    if signal < 0 and set(fb.reasons) & {"deadline_too_close", "no_capacity", "already_applied"}:
        signal = 0.0
    if signal:
        now = datetime.now(UTC)
        for key in feature_keys(call, company):
            pw = session.get(PreferenceWeight, key) or PreferenceWeight(key=key, delta=0.0, observations=0)
            pw.delta = max(-PER_KEY_LIMIT, min(PER_KEY_LIMIT, pw.delta + signal * learning_rate))
            pw.observations += 1
            pw.updated_at = now
            session.add(pw)
    session.flush()
    return row


def preference_adjustment(session: Session, call: Call, company: dict | None = None) -> tuple[float, list[str]]:
    keys = feature_keys(call, company)
    rows = session.execute(select(PreferenceWeight).where(PreferenceWeight.key.in_(keys))).scalars().all()
    total = sum(r.delta for r in rows)
    return total, [f"{r.key}({r.delta:+.1f})" for r in rows if r.delta]
