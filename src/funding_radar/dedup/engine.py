"""Deduplication Engine: detección de duplicados, versionado y cambios (p.ej. ampliaciones de plazo).

- Identidad dentro de una fuente: (source_id, external_id).
- Duplicados entre registros: huella del título normalizado + similitud difusa (rapidfuzz) restringida
  por organismo / fecha de cierre, y emparejamiento de pistas de agregadores con la convocatoria oficial.
- Versiones: hash del contenido sustantivo; cada cambio genera CallVersion con el diff y su tipo.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, date, datetime
from typing import Any

from rapidfuzz import fuzz
from sqlalchemy import select
from sqlalchemy.orm import Session

from funding_radar.analyzer.textutils import normalize
from funding_radar.models import Call, CallVersion
from funding_radar.schemas import CallRecord

STOPWORDS = {"de", "la", "el", "los", "las", "del", "y", "en", "para", "por", "a", "al", "con", "the", "of", "and",
             "for", "to", "in", "on", "convocatoria", "resolucion", "call", "open", "ayudas", "subvenciones"}
TRACKED_FIELDS = ("title", "deadline", "open_date", "total_budget_eur", "individual_max_eur", "per_project_max_eur",
                  "funding_type", "participation", "official_url", "deadline_text", "status_reported", "funding_rate_pct",
                  "eligible_countries", "beneficiary_types", "regions")


def title_key(title: str) -> str:
    t = normalize(title)
    t = re.sub(r"\b\d{1,2}\s+de\s+[a-z]+\s+de\s+\d{4}\b", " ", t)  # fechas en texto
    t = re.sub(r"[^a-z0-9 ]", " ", t)
    return " ".join(w for w in t.split() if w not in STOPWORDS and len(w) > 1)


def fingerprint(rec: CallRecord) -> str:
    org = normalize(str(rec.organism.value or ""))[:60]
    return hashlib.sha256(f"{title_key(rec.title)}|{org}".encode()).hexdigest()


def _fact_value(rec_dict: dict, f: str) -> Any:
    v = rec_dict.get(f)
    return v.get("value") if isinstance(v, dict) and "status" in v else v


def content_hash(rec: CallRecord) -> str:
    d = rec.model_dump(mode="json")
    core = {f: _fact_value(d, f) for f in TRACKED_FIELDS}
    core["documents"] = sorted(str(x.get("id") or x.get("url")) for x in rec.documents)
    return hashlib.sha256(json.dumps(core, sort_keys=True, default=str).encode()).hexdigest()


def diff_records(old: dict, new: dict) -> list[dict]:
    changes = []
    for f in TRACKED_FIELDS + ("documents",):
        if f == "documents":
            ov = sorted(str(x.get("id") or x.get("url")) for x in old.get("documents", []))
            nv = sorted(str(x.get("id") or x.get("url")) for x in new.get("documents", []))
        else:
            ov, nv = _fact_value(old, f), _fact_value(new, f)
        if ov == nv:
            continue
        kind = "modified"
        if f == "deadline" and ov and nv:
            kind = "deadline_extended" if str(nv) > str(ov) else "deadline_shortened"
        elif f == "deadline" and nv and not ov:
            kind = "deadline_published"
        elif f in ("total_budget_eur", "individual_max_eur", "per_project_max_eur"):
            kind = "budget_changed"
        elif f == "documents":
            kind = "documents_changed"
        elif f == "status_reported":
            kind = "status_changed"
        changes.append({"field": f, "old": ov, "new": nv, "kind": kind})
    return changes


class DedupEngine:
    def __init__(self, session: Session, similarity_threshold: int = 92, lead_threshold: int = 85):
        self.s = session
        self.th = similarity_threshold
        self.lead_th = lead_threshold

    def upsert(self, source_id: int, rec: CallRecord, raw_payload: dict | None,
               derived: dict[str, Any]) -> tuple[Call, str, list[dict]]:
        """Inserta o actualiza. Devuelve (call, 'new'|'updated'|'unchanged', cambios)."""
        now = datetime.now(UTC)
        rec_json = rec.model_dump(mode="json")
        h = content_hash(rec)
        call = self.s.execute(select(Call).where(Call.source_id == source_id, Call.external_id == rec.external_id)
                              ).scalar_one_or_none()
        if call is None:
            call = Call(source_id=source_id, external_id=rec.external_id, record=rec_json, content_hash=h,
                        fingerprint=fingerprint(rec), title=rec.title, source_url=rec.source_url,
                        first_seen_at=now, last_seen_at=now, last_changed_at=now, current_version=1)
            self._apply_derived(call, rec, derived)
            self.s.add(call)
            self.s.flush()
            self.s.add(CallVersion(call_id=call.id, version=1, content_hash=h, record=rec_json,
                                   raw_payload=raw_payload, changes=[]))
            self.link_duplicates(call, rec)
            return call, "new", []
        call.last_seen_at = now
        if call.content_hash == h:
            call.record = rec_json  # refresca evidencias/fechas de captura sin nueva versión
            self._apply_derived(call, rec, derived)
            return call, "unchanged", []
        changes = diff_records(call.record or {}, rec_json)
        call.current_version += 1
        call.content_hash = h
        call.record = rec_json
        call.title = rec.title
        call.last_changed_at = now
        call.fingerprint = fingerprint(rec)
        self._apply_derived(call, rec, derived)
        self.s.add(CallVersion(call_id=call.id, version=call.current_version, content_hash=h, record=rec_json,
                               raw_payload=raw_payload, changes=changes))
        return call, "updated", changes

    @staticmethod
    def _apply_derived(call: Call, rec: CallRecord, d: dict[str, Any]) -> None:
        call.official_url = rec.official_url.value
        call.organism = rec.organism.value
        call.programme = (rec.programme.value or "")[:500] or None
        call.country = rec.country.value
        call.funding_type = rec.funding_type.value.value if rec.funding_type.known else "unknown"
        call.category = rec.category.value.value if rec.category.known else "other"
        call.open_date = rec.open_date.value
        call.deadline = rec.deadline.value
        call.total_budget_eur = rec.total_budget_eur.value
        call.individual_max_eur = rec.individual_max_eur.value
        call.participation = rec.participation.value.value if rec.participation.known else "unknown"
        call.admin_complexity = rec.admin_complexity.value.value if rec.admin_complexity.known else "unknown"
        call.keywords = rec.keywords[:40]
        call.lead_only = rec.lead_only
        for k, v in d.items():
            setattr(call, k, v)

    def link_duplicates(self, call: Call, rec: CallRecord) -> int | None:
        """Marca `call` como duplicado de un registro existente equivalente (el más antiguo / oficial)."""
        key = title_key(rec.title)
        if not key:
            return None
        # Memoria: sólo se leen las columnas ligeras necesarias (no el JSON completo de cada convocatoria),
        # por lotes y sin cargar objetos ORM. El candidato elegido se carga al final.
        cols = (Call.id, Call.title, Call.fingerprint, Call.organism, Call.deadline, Call.lead_only, Call.programme)
        stmt = (select(*cols).where(Call.id != call.id, Call.duplicate_of_id.is_(None))
                .execution_options(yield_per=500))
        best: tuple[int, int] | None = None
        call_org = normalize(call.organism) if call.organism else None
        for c in self.s.execute(stmt):
            same_fp = c.fingerprint == call.fingerprint
            sim = fuzz.token_set_ratio(key, title_key(c.title))
            if rec.lead_only and not c.lead_only:
                acr = normalize(str(c.programme or ""))
                first_word = acr.split(" ")[0] if acr else ""
                if len(first_word) >= 4 and normalize(rec.title).startswith(first_word):
                    sim = max(sim, 90)
                ok = sim >= self.lead_th
            else:
                same_org = bool(c.organism and call_org and normalize(c.organism) == call_org)
                same_deadline = bool(c.deadline and call.deadline and c.deadline == call.deadline)
                ok = same_fp or (sim >= self.th and (same_org or same_deadline))
            if ok and (best is None or sim > best[0]):
                best = (sim, c.id)
        if best is None:
            return None
        other = self.s.get(Call, best[1])
        # El registro oficial / más antiguo es el canónico
        if (call.lead_only and not other.lead_only) or (call.lead_only == other.lead_only and other.id < call.id):
            call.duplicate_of_id = other.id
        else:
            other.duplicate_of_id = call.id
        return other.id


def days_until(d: date | None, today: date | None = None) -> int | None:
    return (d - (today or date.today())).days if d else None
