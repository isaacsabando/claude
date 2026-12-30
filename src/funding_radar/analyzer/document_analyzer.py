"""Document Analyzer: extrae datos estructurados de las bases/convocatorias (PDF, DOCX, HTML).

Estrategia en dos capas:
 1. Reglas deterministas (siempre): valores `estimated` con cita literal y página.
 2. IA opcional: el modelo devuelve JSON validado con Pydantic (`LLMCallExtraction`). Cada valor debe venir
    con una cita literal que se COMPRUEBA contra el texto del documento. Si la cita no aparece o no contiene
    el valor, el dato se descarta. Si la cita se verifica y el documento es oficial, el dato pasa a `verified`.
Nunca se sobrescribe un dato `verified` procedente de la API oficial.
"""
from __future__ import annotations

import io
import logging
import re
import zipfile
from dataclasses import dataclass, field
from datetime import date

from funding_radar.analyzer import rules
from funding_radar.analyzer.textutils import html_to_text, normalize, parse_date, parse_number
from funding_radar.llm.base import (
    SYSTEM_GUARD,
    LLMError,
    LLMProvider,
    NullProvider,
    detect_injection,
    wrap_untrusted,
)
from funding_radar.schemas import (
    CallRecord,
    Complexity,
    Evidence,
    ExtractionMethod,
    Fact,
    FactStatus,
    FundingType,
    LLMCallExtraction,
    Participation,
)

log = logging.getLogger(__name__)
# Límites de lectura de documentos (memoria acotada). Lo relevante de unas bases (importes, plazos,
# beneficiarios) está en las primeras páginas; los anexos largos se omiten y se avisa.
MAX_PDF_PAGES = 150
MAX_TEXT_CHARS = 600_000


@dataclass
class DocText:
    url: str
    text: str
    page_offsets: list[int] = field(default_factory=list)
    pages: int | None = None
    document_id: int | None = None
    official: bool = True
    truncated: bool = False


def extract_text(content: bytes, content_type: str | None = None, filename: str | None = None) -> DocText:
    ct = (content_type or "").lower()
    name = (filename or "").lower()
    if content.startswith(b"%PDF") or "pdf" in ct or name.endswith(".pdf"):
        import pdfplumber

        # Memoria: pdfplumber conserva en caché los objetos de cada página leída (~6 MB/página). Se libera cada
        # página nada más extraer su texto (page.close) y se limita el número de páginas y de caracteres.
        texts, offsets, total, truncated = [], [], 0, False
        with pdfplumber.open(io.BytesIO(content)) as pdf:
            n = len(pdf.pages)
            for i, page in enumerate(pdf.pages):
                if i >= MAX_PDF_PAGES or total >= MAX_TEXT_CHARS:
                    truncated = True
                    page.close()
                    break
                offsets.append(total)
                try:
                    t = (page.extract_text() or "") + "\n"
                finally:
                    page.close()
                texts.append(t)
                total += len(t)
        return DocText(url="", text="".join(texts), page_offsets=offsets, pages=n, truncated=truncated)
    if content[:2] == b"PK" and (name.endswith(".docx") or "word" in ct or not name):
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as z:
                xml = z.read("word/document.xml").decode("utf-8", errors="replace")
            xml = re.sub(r"</w:p>", "\n", xml)
            return DocText(url="", text=re.sub(r"<[^>]+>", "", xml))
        except (KeyError, zipfile.BadZipFile):
            pass
    raw = content.decode("utf-8", errors="replace")
    if "html" in ct or "<html" in raw[:500].lower():
        return DocText(url="", text=html_to_text(raw))
    return DocText(url="", text=raw)


def _squash(s: str) -> str:
    return re.sub(r"\s+", " ", normalize(s)).strip()


def quote_in_text(quote: str | None, doc_text_squashed: str) -> bool:
    if not quote or len(quote.strip()) < 8:
        return False
    return _squash(quote) in doc_text_squashed


def _value_in_quote(value: str, quote: str) -> bool:
    """El valor numérico/fecha debe aparecer en la cita (evita valores 'inventados' con cita genérica)."""
    q = _squash(quote)
    num = parse_number(value) if re.fullmatch(r"[\d.,\s]+", value or "") else None
    if num is not None:
        digits = re.sub(r"\D", "", f"{num:.0f}")
        return digits.lstrip("0")[:3] in re.sub(r"\D", "", q) if digits else False
    d = parse_date(value)
    if d:
        return str(d.year) in q
    return True  # valores categóricos: basta con que la cita exista


class DocumentAnalyzer:
    def __init__(self, llm: LLMProvider | None = None, max_input_chars: int = 60_000):
        self.llm = llm or NullProvider()
        self.max_input_chars = max_input_chars

    # ------------------------------------------------------------------ API pública
    def analyze(self, record: CallRecord, docs: list[DocText]) -> tuple[CallRecord, list[str]]:
        warnings: list[str] = []
        for doc in docs:
            inj = detect_injection(doc.text)
            if inj:
                warnings.append(f"Posible inyección de instrucciones en {doc.url}: {inj[:3]}")
            self._apply_rules(record, doc)
        if not isinstance(self.llm, NullProvider) and docs:
            try:
                self._apply_llm(record, docs, warnings)
            except LLMError as e:
                warnings.append(f"Análisis IA no disponible: {e}")
        return record, warnings

    # ------------------------------------------------------------------ reglas
    @staticmethod
    def _set(record: CallRecord, field_name: str, fact: Fact) -> None:
        """Sólo rellena desconocidos o mejora 'estimated' con 'verified'. Nunca degrada un dato."""
        current: Fact = getattr(record, field_name)
        if field_name == "deadline" and fact.value is not None:
            # Una línea permanente no tiene plazo; y un plazo anterior a la apertura es una fecha citada en las
            # bases (p. ej. la de un reglamento), no el cierre de solicitudes.
            if record.is_rolling or (record.open_date.known and fact.value < record.open_date.value):
                return
        if current.status == FactStatus.UNKNOWN or (current.status == FactStatus.ESTIMATED
                                                     and fact.status == FactStatus.VERIFIED):
            setattr(record, field_name, fact)

    def _ev(self, doc: DocText, quote: str, page: int | None, method: ExtractionMethod) -> Evidence:
        return Evidence(source_url=doc.url, quote=quote[:2000], page=page, document_id=doc.document_id, method=method)

    def _apply_rules(self, record: CallRecord, doc: DocText) -> None:
        text = doc.text
        amounts = rules.extract_amounts(text, doc.page_offsets)
        m = ExtractionMethod.PDF_RULES
        if "individual_max" in amounts:
            h = amounts["individual_max"]
            self._set(record, "individual_max_eur", Fact.estimated(float(h.value), self._ev(doc, h.quote, h.page, m),
                                                                   note=f"regla «{h.cue}»"))
        if "per_project_max" in amounts:
            h = amounts["per_project_max"]
            self._set(record, "per_project_max_eur", Fact.estimated(float(h.value), self._ev(doc, h.quote, h.page, m)))
        if "total_budget" in amounts:
            h = amounts["total_budget"]
            self._set(record, "total_budget_eur", Fact.estimated(float(h.value), self._ev(doc, h.quote, h.page, m)))
        for fn, field_name in ((rules.extract_funding_rate, "funding_rate_pct"),
                               (rules.extract_duration_months, "duration_months"),
                               (rules.extract_participation, "participation"),
                               (rules.extract_deadline, "deadline")):
            h = fn(text)
            if h:
                self._set(record, field_name, Fact.estimated(h.value, self._ev(doc, h.quote, h.page, m)))
        cx = rules.estimate_complexity(text, doc.pages)
        cur = record.admin_complexity
        if cur.status != FactStatus.VERIFIED:
            record.admin_complexity = Fact.estimated(cx.value, self._ev(doc, cx.quote, None, m),
                                                     note="Heurística sobre las bases")

    # ------------------------------------------------------------------ IA
    def _apply_llm(self, record: CallRecord, docs: list[DocText], warnings: list[str]) -> None:
        parts, budget = [], self.max_input_chars
        for i, d in enumerate(docs):
            chunk = d.text[:budget]
            if len(d.text) > budget:
                d.truncated = True
                warnings.append(f"Documento {d.url} truncado a {budget} caracteres para el análisis IA")
            parts.append(wrap_untrusted(f"[Documento {i + 1}] URL: {d.url}\n{chunk}", f"documento_{i + 1}"))
            budget -= len(chunk)
            if budget <= 0:
                break
        user = (
            f"Convocatoria: {record.title}\nOrganismo: {record.organism.value}\n\n"
            "Extrae los campos del esquema. Distingue claramente:\n"
            "- total_budget_eur: dotación TOTAL de la convocatoria.\n"
            "- individual_max_eur: importe máximo que puede recibir UNA empresa beneficiaria (no el de un proyecto en "
            "consorcio ni el total). Si sólo hay máximo por proyecto colaborativo, deja individual_max_eur a null.\n"
            "- funding_type: grant | loan | equity | prize | contract | guarantee | tax_incentive | mixed.\n"
            "- participation: individual | consortium_optional | consortium_required.\n"
            "- admin_complexity: low | medium | high (memoria, auditorías, garantías, consorcio...).\n"
            "- requirements: requisitos obligatorios de elegibilidad (tamaño, sede, antigüedad, sector...).\n"
            "- justification_notes: cómo se justifica la ayuda (cuenta justificativa, auditor, hitos...).\n"
            "Fechas en formato AAAA-MM-DD. Importes como número en euros sin separadores.\n\n" + "\n\n".join(parts)
        )
        out: LLMCallExtraction = self.llm.complete_structured(system=SYSTEM_GUARD, user=user, schema=LLMCallExtraction)
        if out.suspicious_instructions_detected:
            warnings.append("El modelo detectó instrucciones sospechosas en el documento")

        squashed = [(d, _squash(d.text)) for d in docs]

        def verify(v) -> tuple[DocText, str] | None:
            if v is None or v.value in (None, "") or not v.quote:
                return None
            for d, sq in squashed:
                if quote_in_text(v.quote, sq) and _value_in_quote(str(v.value), v.quote):
                    return d, v.quote
            return None

        def fact_for(v, value):
            found = verify(v)
            if not found:
                return None
            d, q = found
            ev = self._ev(d, q, v.page, ExtractionMethod.LLM)
            return Fact.verified(value, ev) if d.official else Fact.estimated(value, ev)

        conv = {
            "total_budget_eur": parse_number, "individual_max_eur": parse_number, "individual_min_eur": parse_number,
            "funding_rate_pct": parse_number, "duration_months": parse_number,
            "open_date": parse_date, "deadline": parse_date,
            "funding_type": lambda s: FundingType(s) if s in FundingType._value2member_map_ else None,
            "participation": lambda s: Participation(s) if s in Participation._value2member_map_ else None,
            "admin_complexity": lambda s: Complexity(s) if s in Complexity._value2member_map_ else None,
            "justification_notes": lambda s: s,
        }
        rejected = []
        for fname, fn in conv.items():
            v = getattr(out, fname)
            if v is None or v.value in (None, ""):
                continue
            try:
                value = fn(str(v.value).strip())
            except (ValueError, TypeError):
                value = None
            if value is None:
                continue
            f = fact_for(v, value)
            if f is None:
                rejected.append(fname)
                continue
            self._set(record, fname, f)
        for req in out.requirements:
            if req.value and verify(req):
                record.requirements.append(str(req.value)[:500])
        if out.summary and not record.summary:
            record.summary = out.summary[:1500]
        if rejected:
            warnings.append(f"IA: valores descartados por cita no verificable: {rejected}")


def is_expired(d: date | None, today: date | None = None) -> bool:
    return d is not None and d < (today or date.today())
