"""Opportunity Scorer: puntuación 0-100 configurable (config/scoring.yaml + overrides en BD).

El encaje económico se evalúa sobre el PRESUPUESTO INDIVIDUAL ANUAL estimado para nuestra empresa,
nunca sobre la dotación total de la convocatoria ni sobre el presupuesto total de un consorcio.
"""
from __future__ import annotations

import re
from datetime import date

from funding_radar.analyzer.textutils import normalize
from funding_radar.schemas import (
    CallRecord,
    CallStatus,
    EligibilityResult,
    EligibilityVerdict,
    FactStatus,
    Participation,
    ScoreComponent,
    ScoreResult,
)


def compute_status(rec: CallRecord, today: date | None = None) -> CallStatus:
    """Estado calculado con fechas (el estado publicado por la fuente no es fiable)."""
    today = today or date.today()
    if rec.deadline.known and rec.deadline.value < today:
        return CallStatus.CLOSED
    if rec.open_date.known and rec.open_date.value > today:
        return CallStatus.FORTHCOMING
    if rec.deadline.known:
        return CallStatus.OPEN
    if rec.status_reported == "open":
        return CallStatus.OPEN
    return CallStatus.UNKNOWN


def annual_individual_budget(rec: CallRecord, cfg: dict) -> tuple[float | None, FactStatus, str]:
    b = cfg.get("budget", {})
    size = max(1, int(b.get("default_consortium_size", 6)))
    if rec.individual_max_eur.known:
        amount, status, how = float(rec.individual_max_eur.value), rec.individual_max_eur.status, "importe máximo por beneficiario"
    elif rec.per_project_max_eur.known:
        if rec.participation.value == Participation.INDIVIDUAL:
            amount, status, how = float(rec.per_project_max_eur.value), FactStatus.ESTIMATED, "máximo por proyecto (individual)"
        else:
            amount = float(rec.per_project_max_eur.value) / size
            status, how = FactStatus.ESTIMATED, f"máximo por proyecto / {size} socios (estimación)"
    else:
        return None, FactStatus.UNKNOWN, "importe individual desconocido"
    if rec.duration_months.known and rec.duration_months.value and rec.duration_months.value > 12:
        years = rec.duration_months.value / 12
        amount /= years
        how += f", anualizado en {years:.1f} años"
        status = FactStatus.ESTIMATED if status == FactStatus.VERIFIED else status
    return amount, status, how


def _budget_fit(amount: float | None, b: dict) -> tuple[float, str]:
    if amount is None:
        return 0.5, "Importe individual desconocido: puntuación neutra"
    lo, hi = b.get("preferred_min_eur", 10000), b.get("preferred_max_eur", 100000)
    exc, low = b.get("exceptional_max_eur", 150000), b.get("low_priority_above_eur", 200000)
    if amount < lo:
        return 0.4 + 0.4 * amount / lo, f"{amount:,.0f} €/año: por debajo del rango preferente"
    if amount <= hi:
        return 1.0, f"{amount:,.0f} €/año: dentro del rango preferente"
    if amount <= exc:
        return 0.75, f"{amount:,.0f} €/año: rango excepcional (hasta {exc:,.0f} €)"
    if amount <= low:
        return 0.45, f"{amount:,.0f} €/año: por encima del rango excepcional"
    return 0.1, f"{amount:,.0f} €/año: superior a {low:,.0f} € (baja prioridad por defecto)"


def _contains(hay: str, term: str) -> bool:
    """Términos cortos (IoT, data...) como palabra completa; los largos como subcadena."""
    if len(term) <= 4:
        return re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", hay) is not None
    return term in hay


def _tech_fit(rec: CallRecord, company: dict) -> tuple[float, str, list[str]]:
    tp = company.get("technology_profile", {})
    text = normalize(" ".join([rec.title, rec.summary or "", " ".join(rec.keywords), " ".join(rec.requirements),
                               str(rec.programme.value or "")]))
    title = normalize(rec.title + " " + str(rec.programme.value or ""))
    matched, total = [], 0.0
    for group, mult in (("primary", 1.0), ("secondary", 0.5)):
        for item in tp.get(group, []):
            term = item["term"] if isinstance(item, dict) else str(item)
            w = float(item.get("weight", 1.0)) if isinstance(item, dict) else 1.0
            t = normalize(term)
            if _contains(title, t):  # una coincidencia en el título pesa el doble que en el cuerpo
                matched.append(term.upper())
                total += 2 * w * mult
            elif _contains(text, t):
                matched.append(term)
                total += w * mult
    excluded = [t for t in tp.get("excluded", []) if normalize(t) in text]
    if excluded:
        return 0.0, f"Sector excluido: {excluded}", matched
    raw = min(1.0, total / 3.0)
    return raw, (f"Coincidencias: {', '.join(matched[:8])}" if matched else "Sin coincidencias con el perfil tecnológico"), matched


def _timing(rec: CallRecord, status: CallStatus, t: dict, company: dict, today: date) -> tuple[float, str]:
    if status == CallStatus.CLOSED:
        return 0.0, "Convocatoria cerrada"
    if rec.is_rolling:
        return float(t.get("rolling_score", 0.8)), "Convocatoria abierta permanentemente"
    if not rec.deadline.known:
        if status == CallStatus.FORTHCOMING:
            return 0.8, "Próxima apertura"
        return float(t.get("unknown_score", 0.5)), rec.deadline_text or "Plazo desconocido"
    days = (rec.deadline.value - today).days
    min_prep = int(company.get("capacity", {}).get("min_days_to_prepare", 15))
    lo, hi = int(t.get("ideal_min_days", 21)), int(t.get("ideal_max_days", 120))
    if days < min_prep:
        return 0.15, f"Quedan {days} días (< {min_prep} días de preparación)"
    if days < lo:
        return 0.6, f"Quedan {days} días"
    if days <= hi:
        return 1.0, f"Quedan {days} días"
    return 0.75, f"Quedan {days} días (cierre lejano)"


def score_call(rec: CallRecord, elig: EligibilityResult, cfg: dict, company: dict,
               preference_adjustment: tuple[float, list[str]] = (0.0, []), today: date | None = None) -> ScoreResult:
    today = today or date.today()
    w = cfg.get("weights", {})
    status = compute_status(rec, today)
    amount, amount_status, how = annual_individual_budget(rec, cfg)
    comps: list[ScoreComponent] = []

    def add(name: str, raw: float, expl: str) -> None:
        comps.append(ScoreComponent(name=name, weight=float(w.get(name, 0)), raw=max(0.0, min(1.0, raw)),
                                    points=0.0, explanation=expl))

    raw, expl = _budget_fit(amount, cfg.get("budget", {}))
    add("budget_fit", raw, f"{expl} ({how}; dato {amount_status.value})")
    ft = rec.funding_type.value.value if rec.funding_type.known else "unknown"
    add("funding_type", float(cfg.get("funding_type_scores", {}).get(ft, 0.4)), f"Modalidad: {ft} ({rec.funding_type.status.value})")
    tech_raw, expl, _ = _tech_fit(rec, company)
    add("tech_fit", tech_raw, expl)
    part = rec.participation.value.value if rec.participation.known else "unknown"
    add("participation", float(cfg.get("participation_scores", {}).get(part, 0.5)), f"Participación: {part}")
    cx = rec.admin_complexity.value.value if rec.admin_complexity.known else "unknown"
    add("admin_complexity", float(cfg.get("complexity_scores", {}).get(cx, 0.5)), f"Complejidad administrativa: {cx}")
    add("eligibility", float(cfg.get("eligibility_scores", {}).get(elig.verdict.value, 0.5)), f"Elegibilidad: {elig.verdict.value}")
    raw, expl = _timing(rec, status, cfg.get("timing", {}), company, today)
    add("timing", raw, expl)

    total_w = sum(c.weight for c in comps) or 1.0
    for c in comps:
        c.points = round(100 * c.weight / total_w * c.raw, 2)
    score = sum(c.points for c in comps)

    cat = rec.category.value.value if rec.category.known else None
    bonus = float(cfg.get("category_bonus", {}).get(cat, 0)) if cat else 0.0
    if bonus:
        comps.append(ScoreComponent(name="category_bonus", weight=0, raw=0, points=bonus, explanation=f"Categoría {cat}"))
        score += bonus
    adj, adj_keys = preference_adjustment
    max_adj = float(cfg.get("feedback", {}).get("max_adjustment_points", 10))
    adj = max(-max_adj, min(max_adj, adj))
    if adj:
        comps.append(ScoreComponent(name="feedback", weight=0, raw=0, points=round(adj, 2),
                                    explanation=f"Ajuste por decisiones previas: {', '.join(adj_keys[:5])}"))
        score += adj

    caps: list[str] = []
    b = cfg.get("budget", {})
    if amount is not None and amount > b.get("low_priority_above_eur", 200000):
        cap = float(b.get("low_priority_score_cap", 40))
        if score > cap:
            score = cap
            caps.append(f"Presupuesto individual > {b.get('low_priority_above_eur'):,} €: tope {cap:.0f}")
    if elig.verdict == EligibilityVerdict.NOT_ELIGIBLE:
        cap = float(cfg.get("not_eligible_score_cap", 15))
        if score > cap:
            score = cap
            caps.append(f"No elegible: tope {cap:.0f}")
    gates = cfg.get("gates", {})
    if tech_raw < float(gates.get("tech_fit_min", 0.3)):
        cap = float(gates.get("low_tech_fit_score_cap", 55))
        if score > cap:
            score = cap
            caps.append(f"Encaje tecnológico bajo: tope {cap:.0f}")
    if status == CallStatus.CLOSED and score > 10:
        score = 10.0
        caps.append("Convocatoria cerrada: tope 10")
    score = round(max(0.0, min(100.0, score)), 1)

    th = cfg.get("priority_thresholds", {"high": 70, "medium": 45})
    key_facts = [rec.deadline, rec.funding_type, rec.participation, rec.admin_complexity]
    vals = [1.0 if f.status == FactStatus.VERIFIED else 0.5 if f.status == FactStatus.ESTIMATED else 0.0 for f in key_facts]
    vals.append(1.0 if amount_status == FactStatus.VERIFIED else 0.5 if amount_status == FactStatus.ESTIMATED else 0.0)
    confidence = round(sum(vals) / len(vals), 2)
    priority = "high" if score >= th["high"] else "medium" if score >= th["medium"] else "low"
    if priority == "high" and confidence < float(gates.get("min_confidence_for_high", 0.45)):
        priority = "medium"
        caps.append(f"Confianza de datos {confidence:.2f}: prioridad limitada a media")

    return ScoreResult(score=score, priority=priority, components=comps, caps_applied=caps, data_confidence=confidence,
                       annual_individual_budget_eur=round(amount, 2) if amount is not None else None,
                       annual_budget_status=amount_status,
                       recommendation=recommend(rec, elig, priority, status, confidence, amount))


def recommend(rec: CallRecord, elig: EligibilityResult, priority: str, status: CallStatus, confidence: float,
              amount: float | None) -> str:
    if status == CallStatus.CLOSED:
        return "Cerrada. Vigilar si es recurrente para la próxima edición."
    if elig.verdict == EligibilityVerdict.NOT_ELIGIBLE:
        fails = [c.requirement for c in elig.checks if c.mandatory and c.result.value == "fail"]
        return f"Descartar: no se cumple «{fails[0] if fails else 'requisito obligatorio'}»."
    steps = []
    if rec.lead_only:
        steps.append("confirmar los datos en la convocatoria oficial")
    if amount is None:
        steps.append("determinar el importe individual en las bases")
    unknown = [c.requirement for c in elig.checks if c.mandatory and c.result.value == "unknown"]
    if unknown:
        steps.append("verificar: " + "; ".join(unknown[:2]))
    if priority == "high":
        head = "Prioridad ALTA: preparar solicitud"
    elif priority == "medium":
        head = "Prioridad MEDIA: revisar bases y decidir"
    else:
        head = "Prioridad BAJA: sólo si hay capacidad disponible"
    if confidence < 0.5:
        head += " (datos incompletos)"
    return head + (". Pasos: " + ", ".join(steps) + "." if steps else ".")
