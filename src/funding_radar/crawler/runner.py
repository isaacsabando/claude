"""Call Crawler / pipeline: fuente → registros en bruto → normalización → documentos → dedup/versionado
→ elegibilidad → scoring → notificaciones. Cada elemento se procesa de forma aislada: un error no detiene
el resto y queda registrado en `crawl_runs.errors` y en la salud de la fuente.
"""
from __future__ import annotations

import logging
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from funding_radar.analyzer.document_analyzer import DocText, DocumentAnalyzer, extract_text
from funding_radar.config_loader import load_config
from funding_radar.connectors.base import SourceSpec
from funding_radar.connectors.registry import build_connector
from funding_radar.dedup.engine import DedupEngine
from funding_radar.eligibility.checker import check_eligibility
from funding_radar.feedback.engine import preference_adjustment
from funding_radar.http.client import EvidenceStore, FetchError, PoliteClient
from funding_radar.models import Call, CrawlRun, RawDocument, Source
from funding_radar.notify.engine import on_call_processed
from funding_radar.schemas import CallRecord
from funding_radar.scoring.scorer import compute_status, score_call

log = logging.getLogger(__name__)
MAX_DOC_BYTES = 25 * 1024 * 1024
FAILURES_BEFORE_ERROR = 5
RESCORE_BATCH = 200


def sync_sources_from_yaml(session: Session, config_dir=None) -> int:
    """Crea las fuentes del YAML que no existan. No pisa cambios hechos desde la UI (estado, frecuencia)."""
    data = load_config("sources", None, config_dir)
    n = 0
    for s in data.get("sources", []):
        src = session.execute(select(Source).where(Source.key == s["key"])).scalar_one_or_none()
        if src is None:
            src = Source(key=s["key"], name=s["name"], base_url=s["base_url"], method=s["method"],
                         connector=s.get("connector"), reliability=s.get("reliability", "official"),
                         jurisdiction=s.get("jurisdiction", "ES"), tier=s.get("tier", 3),
                         status=s.get("status", "candidate"), check_every_hours=s.get("check_every_hours", 24),
                         min_interval_s=s.get("min_interval_s"), terms_url=s.get("terms_url"), notes=s.get("notes"),
                         config=s.get("config", {}), discovered_by="seed")
            session.add(src)
            n += 1
        else:  # la configuración técnica del conector sí se actualiza desde el YAML
            src.config = s.get("config", src.config)
            src.connector = s.get("connector", src.connector)
            src.base_url = s.get("base_url", src.base_url)
            src.notes = s.get("notes", src.notes)
    session.flush()
    return n


class Pipeline:
    def __init__(self, session: Session, client: PoliteClient | None = None, analyzer: DocumentAnalyzer | None = None,
                 evidence: EvidenceStore | None = None, today: date | None = None):
        self.s = session
        self._client = client
        self.analyzer = analyzer or DocumentAnalyzer()
        self._evidence = evidence
        self.today = today
        self.company = load_config("company", session)
        self.scoring = load_config("scoring", session)
        self.dedup = DedupEngine(session)

    @property
    def client(self) -> PoliteClient:
        if self._client is None:
            self._client = PoliteClient()
        return self._client

    @property
    def evidence(self) -> EvidenceStore:
        if self._evidence is None:
            self._evidence = EvidenceStore()
        return self._evidence

    # --------------------------------------------------------------------------- fuentes
    def due_sources(self, force: bool = False) -> list[Source]:
        now = datetime.now(UTC)
        out = []
        for src in self.s.execute(select(Source).where(Source.status == "active", Source.connector.is_not(None))).scalars():
            last = src.last_checked_at
            if last is not None and last.tzinfo is None:
                last = last.replace(tzinfo=UTC)
            if force or last is None or last + timedelta(hours=src.check_every_hours) <= now:
                out.append(src)
        return out

    def run_due(self, force: bool = False) -> list[CrawlRun]:
        return [self.run_source(src) for src in self.due_sources(force)]

    def run_source(self, src: Source, limit: int | None = None) -> CrawlRun:
        run = CrawlRun(source_id=src.id, status="running")
        self.s.add(run)
        self.s.flush()
        spec = SourceSpec(key=src.key, base_url=src.base_url, reliability=src.reliability,
                          min_interval_s=src.min_interval_s, config=src.config or {})
        errors: list[str] = []
        try:
            connector = build_connector(src.connector, spec, self.client)
            for i, raw in enumerate(connector.fetch()):
                if limit is not None and i >= limit:
                    break
                run.items_seen += 1
                try:
                    with self.s.begin_nested():
                        rec = connector.normalize(raw)
                        outcome = self.process_record(src, rec, raw.payload)
                    if outcome == "new":
                        run.items_new += 1
                    elif outcome == "updated":
                        run.items_updated += 1
                except Exception as e:
                    log.exception("Error procesando %s/%s", src.key, raw.external_id)
                    errors.append(f"{raw.external_id}: {type(e).__name__}: {e}"[:500])
                self.s.commit()
            errors.extend(connector.errors)
            run.status = "ok" if not errors else "partial"
            src.last_success_at = datetime.now(UTC)
            src.consecutive_failures = 0
            src.last_error = errors[-1] if errors else None
        except Exception as e:
            log.exception("Fallo rastreando %s", src.key)
            errors.append(f"{type(e).__name__}: {e}"[:1000])
            run.status = "error"
            src.consecutive_failures += 1
            src.last_error = errors[-1]
            if src.consecutive_failures >= FAILURES_BEFORE_ERROR:
                src.status = "error"
        run.errors = errors[:200]
        run.finished_at = datetime.now(UTC)
        src.last_checked_at = run.finished_at
        self.s.commit()
        return run

    # --------------------------------------------------------------------------- elemento
    def process_record(self, src: Source, rec: CallRecord, raw_payload: dict | None) -> str:
        warnings: list[str] = []
        cfg = src.config or {}
        if cfg.get("download_documents") and rec.documents:
            docs = self._load_documents(src, rec, int(cfg.get("max_documents_per_call", 3)), warnings)
            if docs:
                rec, w = self.analyzer.analyze(rec, docs)
                warnings.extend(w)
        status = compute_status(rec, self.today)
        derived = {"status": status.value, "analysis_status": "done"}
        call, outcome, changes = self.dedup.upsert(src.id, rec, raw_payload, derived)
        self.evaluate(call, rec, warnings)
        on_call_processed(self.s, call, outcome, changes)
        return outcome

    def evaluate(self, call: Call, rec: CallRecord | None = None, warnings: list[str] | None = None) -> None:
        rec = rec or CallRecord.model_validate(call.record)
        elig = check_eligibility(rec, self.company, self.today)
        adj = preference_adjustment(self.s, call, self.company)
        sc = score_call(rec, elig, self.scoring, self.company, adj, self.today)
        call.status = compute_status(rec, self.today).value
        call.eligibility_verdict = elig.verdict.value
        call.eligibility = elig.model_dump(mode="json")
        call.score = sc.score
        call.priority = sc.priority
        call.annual_individual_eur = sc.annual_individual_budget_eur
        detail = sc.model_dump(mode="json")
        if warnings is not None:
            detail["warnings"] = warnings
        elif call.score_detail and call.score_detail.get("warnings"):
            detail["warnings"] = call.score_detail["warnings"]
        call.score_detail = detail

    def rescore_all(self) -> int:
        """Recalcula estado/elegibilidad/puntuación (cambios de fecha, de configuración o de feedback)."""
        self.company = load_config("company", self.s)
        self.scoring = load_config("scoring", self.s)
        # Memoria: por lotes de RESCORE_BATCH, confirmando y liberando los objetos de cada lote.
        ids = list(self.s.execute(select(Call.id).order_by(Call.id)).scalars())
        n = 0
        for i in range(0, len(ids), RESCORE_BATCH):
            for call in self.s.execute(select(Call).where(Call.id.in_(ids[i:i + RESCORE_BATCH]))).scalars():
                self.evaluate(call)
                n += 1
            self.s.commit()
            self.s.expunge_all()
        return n

    # --------------------------------------------------------------------------- documentos
    def _load_documents(self, src: Source, rec: CallRecord, max_docs: int, warnings: list[str]) -> list[DocText]:
        docs: list[DocText] = []
        # Prioriza el texto de la convocatoria en castellano y los PDF
        ordered = sorted(rec.documents, key=lambda d: (0 if "castellano" in str(d.get("description", "")).lower() else 1,
                                                       0 if str(d.get("name", "")).lower().endswith(".pdf") else 1))
        for d in ordered[:max_docs]:
            url = d.get("url")
            if not url:
                continue
            try:
                res = self.client.fetch(url, min_interval_s=src.min_interval_s, ttl_s=7 * 24 * 3600)
            except FetchError as e:
                warnings.append(f"No se pudo descargar {url}: {e}")
                continue
            if len(res.content) > MAX_DOC_BYTES:
                warnings.append(f"Documento demasiado grande, omitido: {url}")
                continue
            sha, path = self.evidence.put(res.content, suffix=_suffix(d.get("name"), res.content_type))
            raw_doc = self.s.execute(select(RawDocument).where(RawDocument.url == url, RawDocument.sha256 == sha)
                                     ).scalar_one_or_none()
            if raw_doc is None or raw_doc.text_extracted is None:
                try:
                    dt = extract_text(res.content, res.content_type, d.get("name"))
                except Exception as e:  # noqa: BLE001 - PDF corrupto o formato no soportado
                    warnings.append(f"No se pudo extraer texto de {url}: {e}")
                    continue
                if raw_doc is None:
                    raw_doc = RawDocument(source_id=src.id, url=url, http_status=res.status, content_type=res.content_type,
                                          sha256=sha, size_bytes=len(res.content), storage_path=str(path))
                    self.s.add(raw_doc)
                if dt.truncated:
                    warnings.append(f"Documento largo: sólo se han analizado las primeras páginas ({url})")
                raw_doc.text_extracted, raw_doc.pages = dt.text, dt.pages
                self.s.flush()
                offsets = dt.page_offsets
            else:
                offsets = []
            docs.append(DocText(url=url, text=raw_doc.text_extracted or "", page_offsets=offsets, pages=raw_doc.pages,
                                document_id=raw_doc.id, official=src.reliability != "third_party"))
            d["document_id"] = raw_doc.id
        return docs


def _suffix(name: str | None, ct: str | None) -> str:
    n = (name or "").lower()
    for ext in (".pdf", ".docx", ".doc", ".html", ".odt"):
        if n.endswith(ext):
            return ext
    return ".pdf" if ct and "pdf" in ct else ""
