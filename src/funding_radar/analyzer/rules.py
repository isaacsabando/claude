"""Extracción determinista basada en reglas. Todos los valores salen como `estimated` con cita literal.

Diseñado para distinguir el importe por beneficiario del presupuesto total de la convocatoria/consorcio.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from funding_radar.analyzer.textutils import context, find_amounts, find_dates, normalize
from funding_radar.schemas import Complexity, Participation

INDIVIDUAL_STRONG = (
    "per third party", "per sme", "per company", "per applicant", "per beneficiary", "per startup",
    "per start-up", "per participant", "per team", "per organisation", "per organization", "per selected",
    "por beneficiario", "por empresa", "por entidad", "por solicitante", "por participante",
    "each third party", "each sme", "each beneficiary", "each company", "each selected",
)
INDIVIDUAL_WEAK = (
    "up to", "maximum of", "maximum amount", "max.", "hasta un maximo de", "cuantia maxima", "importe maximo",
    "ayuda maxima", "como maximo", "hasta", "lump sum", "grant of", "funding of", "premio", "prize",
)
PER_PROJECT = ("per project", "por proyecto", "each project", "per consortium")
TOTAL_CUES = (
    "total budget", "call budget", "overall budget", "total funding", "budget of the call", "total amount",
    "presupuesto total", "dotacion", "credito presupuestario", "importe total", "cuantia total",
    "financiacion de estas subvenciones", "con cargo a", "budget available", "esta convocatoria",
    "de la convocatoria", "this call", "the call is", "cuantia total", "credito total", "presupuesto de la",
)
EXCLUDE_CUES = ("minimis", "facturacion", "turnover", "volumen de negocio", "balance", "capital social",
                "gasto minimo", "minimum eligible", "presupuesto minimo", "inversion minima",
                # sublímites de partidas de gasto (no son el importe de la ayuda)
                "limite de", "viaje", "travel", "subcontrat", "dietas", "gastos de auditoria", "auditor",
                "overheads", "costes indirectos", "equipment costs", "gastos de gestion")


@dataclass
class RuleHit:
    value: object
    quote: str
    page: int | None = None
    cue: str | None = None


def _window(text_norm: str, pos: int, before: int = 140, after: int = 90) -> str:
    return text_norm[max(0, pos - before): pos + after]


def _page_of(pages_offsets: list[int] | None, pos: int) -> int | None:
    if not pages_offsets:
        return None
    page = 1
    for i, off in enumerate(pages_offsets):
        if pos >= off:
            page = i + 1
    return page


def extract_amounts(text: str, pages_offsets: list[int] | None = None) -> dict[str, RuleHit]:
    """Devuelve posibles 'individual_max', 'per_project_max', 'total_budget' con su cita."""
    out: dict[str, RuleHit] = {}
    tnorm = normalize(text)
    best_ind: tuple[int, float, RuleHit] | None = None
    found = find_amounts(text)
    for i, (value, lit, pos) in enumerate(found):
        # Ventanas de contexto que no cruzan otro importe (evita atribuir "per company" al importe equivocado)
        prev_end = found[i - 1][2] + len(found[i - 1][1]) if i > 0 else 0
        next_start = found[i + 1][2] if i + 1 < len(found) else len(text)
        end = pos + len(lit)
        before = tnorm[max(prev_end, pos - 140): pos]
        after = tnorm[end: min(next_start, end + 70)]
        # Las exclusiones (sublímites de gasto, mínimos...) se buscan en todo el contexto, aunque crucen otro
        # importe: «límite de 6.000 euros…, incrementándose hasta los 8.000 euros» es un tope de gasto, no la ayuda.
        wide = tnorm[max(0, pos - 140): pos] + " " + tnorm[pos:end] + " " + after
        if any(c in wide for c in EXCLUDE_CUES):
            continue
        hit = RuleHit(value, context(text, pos, 140), _page_of(pages_offsets, pos))
        if any(c in before[-45:] or c in after[:50] for c in TOTAL_CUES):
            hit.cue = next(c for c in TOTAL_CUES if c in before[-45:] or c in after[:50])
            if "total_budget" not in out or value > float(out["total_budget"].value):
                out["total_budget"] = hit
            continue
        if any(c in after or c in before[-40:] for c in INDIVIDUAL_STRONG):
            hit.cue = next(c for c in INDIVIDUAL_STRONG if c in after or c in before[-40:])
            rank = 3
        elif any(c in after or c in before[-40:] for c in PER_PROJECT):
            hit.cue = next(c for c in PER_PROJECT if c in after or c in before[-40:])
            if "per_project_max" not in out:
                out["per_project_max"] = hit
            continue
        elif any(c in before[-70:] for c in INDIVIDUAL_WEAK):
            hit.cue = next(c for c in INDIVIDUAL_WEAK if c in before[-70:])
            rank = 1
        else:
            continue
        if best_ind is None or rank > best_ind[0] or (rank == best_ind[0] and value > best_ind[1]):
            best_ind = (rank, value, hit)
    if best_ind:
        out["individual_max"] = best_ind[2]
    return out


_PCT = re.compile(r"(\d{1,3}(?:[.,]\d+)?)\s?%")
RATE_CUES = ("intensidad", "funding rate", "financiacion del", "financiara", "cofinanc", "subvencionable",
             "reimbursement rate", "of eligible costs", "de los gastos", "de los costes", "ayuda del", "hasta el")


def extract_funding_rate(text: str) -> RuleHit | None:
    tnorm = normalize(text)
    for m in _PCT.finditer(text):
        v = float(m.group(1).replace(",", "."))
        if not 5 <= v <= 100:
            continue
        win = _window(tnorm, m.start(), 120, 80)
        if any(c in win for c in RATE_CUES) and "capital" not in win and "voto" not in win:
            return RuleHit(v, context(text, m.start(), 120), cue=next(c for c in RATE_CUES if c in win))
    return None


_DUR = re.compile(r"(\d{1,2})\s*(meses|months|mes|month)\b", re.IGNORECASE)


def extract_duration_months(text: str) -> RuleHit | None:
    tnorm = normalize(text)
    for m in _DUR.finditer(text):
        win = _window(tnorm, m.start(), 120, 40)
        if any(c in win for c in ("duracion", "duration", "plazo de ejecucion", "periodo de ejecucion",
                                  "implementation period", "project period", "will last")):
            return RuleHit(float(m.group(1)), context(text, m.start(), 120))
    return None


CONSORTIUM_REQ = ("consortium of at least", "consortia of", "consortium composed", "at least three independent",
                  "at least two independent", "at least three legal entities", "at least two legal entities",
                  "at least three partners", "at least two partners",
                  "agrupacion de", "consorcio formado", "en cooperacion entre", "en colaboracion efectiva",
                  "minimo de dos entidades", "minimo de tres", "proyectos en cooperacion")
INDIVIDUAL_CUES = ("single applicant", "individual applicant", "individual smes", "mono-beneficiary",
                   "solicitud individual", "proyectos individuales", "a titulo individual", "individual companies",
                   "single sme", "single company")
CONSORTIUM_OPT = ("individually or in consortium", "individual or consortium", "individualmente o en cooperacion",
                  "individual o en cooperacion", "single applicants or consortia", "alone or in", "individual o en colaboracion")


def extract_participation(text: str) -> RuleHit | None:
    tnorm = normalize(text)
    for cues, val in ((CONSORTIUM_OPT, Participation.CONSORTIUM_OPTIONAL),
                      (CONSORTIUM_REQ, Participation.CONSORTIUM_REQUIRED),
                      (INDIVIDUAL_CUES, Participation.INDIVIDUAL)):
        for c in cues:
            i = tnorm.find(c)
            if i >= 0:
                return RuleHit(val, context(text, i, 140), cue=c)
    return None


DEADLINE_CUES = ("deadline", "closes", "closing date", "cut-off", "cut off", "submission until", "apply by",
                 "plazo de presentacion", "fecha limite", "finalizara", "hasta el dia", "cierre")


def extract_deadline(text: str, today: date | None = None) -> RuleHit | None:
    tnorm = normalize(text)
    for d, _lit, pos in find_dates(text):
        win = tnorm[max(0, pos - 100): pos]
        if any(c in win for c in DEADLINE_CUES):
            return RuleHit(d, context(text, pos, 100), cue=next(c for c in DEADLINE_CUES if c in win))
    return None


COMPLEXITY_UP = ("auditor", "memoria tecnica", "plan de negocio", "business plan", "consortium agreement",
                 "acuerdo de consorcio", "garantia", "aval", "evaluation by external experts", "interview", "entrevista",
                 "cuenta justificativa", "informe de auditor", "proposal template", "part b")
COMPLEXITY_DOWN = ("simplified", "simplificad", "short application", "declaracion responsable", "lump sum",
                   "tanto alzado", "online form", "formulario online", "one-page", "pitch")


def estimate_complexity(text: str, pages: int | None = None) -> RuleHit:
    tnorm = normalize(text)
    up = [c for c in COMPLEXITY_UP if c in tnorm]
    down = [c for c in COMPLEXITY_DOWN if c in tnorm]
    score = len(up) - len(down) + (2 if pages and pages > 40 else (1 if pages and pages > 20 else 0))
    level = Complexity.HIGH if score >= 4 else (Complexity.MEDIUM if score >= 1 else Complexity.LOW)
    return RuleHit(level, f"indicadores+: {up[:6]}; indicadores-: {down[:6]}; páginas: {pages}")
