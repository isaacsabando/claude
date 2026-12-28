"""Utilidades deterministas de extracción (importes, fechas, modalidad). Sin red ni LLM."""
from __future__ import annotations

import html
import re
import unicodedata
from datetime import date, datetime

from bs4 import BeautifulSoup

from funding_radar.schemas import FundingType, OpportunityCategory

MONTHS = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6, "julio": 7, "agosto": 8,
    "septiembre": 9, "setiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12,
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7, "august": 8,
    "september": 9, "october": 10, "november": 11, "december": 12,
}


def normalize(text: str) -> str:
    t = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def html_to_text(raw: str) -> str:
    soup = BeautifulSoup(raw or "", "html.parser")
    for tag in soup(["script", "style", "noscript", "iframe"]):
        tag.decompose()
    text = soup.get_text("\n")
    text = html.unescape(text)
    text = re.sub(r"[ \t ]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n", text).strip()


def html_links(raw: str) -> list[tuple[str, str]]:
    soup = BeautifulSoup(raw or "", "html.parser")
    return [(a.get("href", ""), a.get_text(" ", strip=True)) for a in soup.find_all("a") if a.get("href")]


_NUM = r"(\d{1,3}(?:[.,\s]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d+)?)"
_AMOUNT_RES = [
    re.compile(r"(?:€|eur|euros?)\s*" + _NUM + r"\s*(mill(?:ones|ón)?|million|m|k|mil)?\b", re.IGNORECASE),
    re.compile(_NUM + r"\s*(mill(?:ones|ón)?|million|m|k|mil)?\s*(?:€|eur\b|euros?\b)", re.IGNORECASE),
]


def parse_number(s: str) -> float | None:
    s = s.strip().replace(" ", "").replace(" ", "")
    if not s:
        return None
    if "," in s and "." in s:
        # el último separador es el decimal
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        parts = s.split(",")
        s = s.replace(",", "") if len(parts[-1]) == 3 and len(parts) > 1 else s.replace(",", ".")
    elif "." in s:
        parts = s.split(".")
        if len(parts[-1]) == 3 and len(parts) > 1:
            s = s.replace(".", "")
    try:
        return float(s)
    except ValueError:
        return None


def _apply_multiplier(value: float, mult: str | None) -> float:
    if not mult:
        return value
    m = mult.lower()
    if m.startswith("mill") or m in ("million", "m"):
        return value * 1_000_000
    if m in ("k", "mil"):
        return value * 1_000
    return value


def find_amounts(text: str) -> list[tuple[float, str, int]]:
    """Devuelve (importe_eur, fragmento_literal, posición) para cada importe detectado."""
    out: list[tuple[float, str, int]] = []
    seen: set[int] = set()
    for rx in _AMOUNT_RES:
        for m in rx.finditer(text):
            if m.start() in seen:
                continue
            val = parse_number(m.group(1))
            if val is None:
                continue
            val = _apply_multiplier(val, m.group(2))
            if val < 100:  # descartar porcentajes/ruido
                continue
            seen.add(m.start())
            out.append((val, m.group(0), m.start()))
    return sorted(out, key=lambda x: x[2])


def context(text: str, pos: int, width: int = 160) -> str:
    a, b = max(0, pos - width), min(len(text), pos + width)
    return " ".join(text[a:b].split())


_DATE_NUM = re.compile(r"\b(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{4})\b")
_DATE_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})")
_DATE_TXT = re.compile(
    r"\b(\d{1,2})\s+(?:de\s+)?([a-záéíóú]+)\s+(?:de\s+|del\s+)?(\d{4})\b|\b([a-z]+)\s+(\d{1,2}),?\s+(\d{4})\b", re.IGNORECASE
)


def parse_date(s: str | None) -> date | None:
    if not s:
        return None
    s = s.strip()
    m = _DATE_ISO.search(s)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    m = _DATE_NUM.search(s)
    if m:
        try:
            return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            return None
    return find_dates(s)[0][0] if find_dates(s) else None


def find_dates(text: str) -> list[tuple[date, str, int]]:
    out = []
    for m in _DATE_TXT.finditer(text):
        try:
            if m.group(1):
                month = MONTHS.get(normalize(m.group(2)))
                if month:
                    out.append((date(int(m.group(3)), month, int(m.group(1))), m.group(0), m.start()))
            else:
                month = MONTHS.get(normalize(m.group(4)))
                if month:
                    out.append((date(int(m.group(6)), month, int(m.group(5))), m.group(0), m.start()))
        except ValueError:
            continue
    for m in _DATE_NUM.finditer(text):
        try:
            out.append((date(int(m.group(3)), int(m.group(2)), int(m.group(1))), m.group(0), m.start()))
        except ValueError:
            continue
    return sorted(out, key=lambda x: x[2])


def parse_iso_datetime(s: str | None) -> date | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00").replace("+0000", "+00:00")).date()
    except ValueError:
        return parse_date(s)


FUNDING_KEYWORDS: list[tuple[FundingType, tuple[str, ...]]] = [
    (FundingType.PRIZE, ("premio", "premios", "prize", "award", "concurso", "competition")),
    (FundingType.CONTRACT, ("licitacion", "contrato", "tender", "procurement", "compra publica", "contratacion")),
    (FundingType.LOAN, ("prestamo", "loan", "participativo", "reembolsable", "anticipo reembolsable")),
    (FundingType.EQUITY, ("capital riesgo", "equity", "inversion en capital", "venture capital", "toma de participacion")),
    (FundingType.GUARANTEE, ("garantia", "aval", "guarantee")),
    (FundingType.TAX_INCENTIVE, ("deduccion fiscal", "ventaja fiscal", "tax credit", "bonificacion fiscal")),
    (FundingType.GRANT, ("subvencion", "fondo perdido", "grant", "ayuda", "ayudas", "lump sum", "financial support",
                         "cofinanciacion", "bono", "bonos", "cheque", "voucher")),
]


def classify_funding_text(text: str) -> tuple[FundingType, str | None]:
    """Clasificación heurística por palabras clave. Devuelve (tipo, palabra que lo justifica)."""
    t = normalize(text)
    hits = []
    for ftype, kws in FUNDING_KEYWORDS:
        for kw in kws:
            if re.search(r"\b" + re.escape(kw) + r"\b", t):
                hits.append((ftype, kw))
                break
    if not hits:
        return FundingType.UNKNOWN, None
    types = {h[0] for h in hits}
    if FundingType.GRANT in types and FundingType.PRIZE in types:
        return FundingType.MIXED, "ayudas y premios"
    return hits[0]


CATEGORY_KEYWORDS: list[tuple[OpportunityCategory, tuple[str, ...]]] = [
    (OpportunityCategory.CASCADE_FSTP, ("open call", "fstp", "financial support to third parties", "cascade",
                                        "convocatoria abierta para terceros")),
    (OpportunityCategory.PAID_PILOT, ("piloto", "pilot", "proof of concept", "prueba de concepto", "testbed")),
    (OpportunityCategory.INNOVATIVE_PROCUREMENT, ("compra publica innovadora", "compra publica de innovacion",
                                                  "pre-commercial procurement", "pcp", "ppi", "cpi")),
    (OpportunityCategory.TECH_CHALLENGE, ("reto", "challenge", "hackathon")),
    (OpportunityCategory.ACCELERATOR, ("aceleradora", "aceleracion", "accelerator", "incubadora", "incubation")),
    (OpportunityCategory.PRIZE_COMPETITION, ("premio", "prize", "award", "concurso")),
    (OpportunityCategory.RDI_CALL, ("i+d", "i+d+i", "investigacion", "research", "innovacion", "innovation",
                                    "desarrollo experimental", "horizon")),
    (OpportunityCategory.TENDER, ("licitacion", "tender")),
]


def classify_category(text: str) -> OpportunityCategory:
    t = normalize(text)
    for cat, kws in CATEGORY_KEYWORDS:
        if any(re.search(r"(?<![\w+])" + re.escape(kw) + r"(?![\w+])", t) for kw in kws):
            return cat
    return OpportunityCategory.PUBLIC_GRANT
