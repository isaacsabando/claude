"""Conector de fichas curadas a mano (config/curated_calls.yaml).

Para líneas que la BDNS no publica como convocatoria propia (p. ej. modalidades del CDTI como «Mi Primer
Proyecto CDTI») y cuya web oficial no admite acceso automatizado. Cada ficha lleva enlace oficial y la nota
de procedencia; todos los datos se marcan `estimated` y la oportunidad `lead_only` hasta verificarla en la
fuente oficial. No se inventan valores: si un campo no figura en la ficha queda como desconocido.
"""
from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path

import yaml

from funding_radar.connectors.base import Connector
from funding_radar.schemas import (
    CallRecord,
    Evidence,
    ExtractionMethod,
    Fact,
    FundingType,
    OpportunityCategory,
    Participation,
    RawCall,
)


def load_curated(path: str | Path) -> list[dict]:
    from funding_radar.settings import get_settings

    p = Path(path)
    if not p.is_absolute():
        p = Path(get_settings().config_dir) / p.name
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    return list(data.get("calls") or [])


class CuratedConnector(Connector):
    name = "curated"

    def fetch(self) -> Iterator[RawCall]:
        for item in load_curated(self.source.config.get("file", "config/curated_calls.yaml")):
            if item.get("source_key", self.source.key) != self.source.key:
                continue
            item = json.loads(json.dumps(item, default=str))  # YAML convierte fechas en date: se guardan como texto
            yield RawCall(source_key=self.source.key, external_id=str(item["id"]), url=item["url"],
                          title=item["title"], payload=item, text=item.get("summary"), fetched_at=datetime.now(UTC))

    def normalize(self, raw: RawCall) -> CallRecord:
        it = raw.payload
        note = it.get("source_note") or "Ficha curada: verificar en la fuente oficial"
        ev = Evidence(source_url=it["url"], quote=note[:2000], method=ExtractionMethod.MANUAL,
                      captured_at=raw.fetched_at)
        est = lambda v, n=None: Fact.estimated(v, ev, note=n or note)  # noqa: E731
        rec = CallRecord(source_key=raw.source_key, external_id=raw.external_id, title=raw.title,
                         source_url=it["url"], lead_only=not it.get("verified", False))
        rec.official_url = est(it["url"])
        for fld in ("organism", "programme", "country"):
            if it.get(fld):
                setattr(rec, fld, est(it[fld]))
        if it.get("regions"):
            rec.regions = est(list(it["regions"]))
        if it.get("funding_type"):
            rec.funding_type = est(FundingType(it["funding_type"]))
        if it.get("category"):
            rec.category = est(OpportunityCategory(it["category"]))
        if it.get("participation"):
            rec.participation = est(Participation(it["participation"]))
        for fld in ("open_date", "deadline"):
            v = it.get(fld)
            if v:
                setattr(rec, fld, est(v if isinstance(v, date) else date.fromisoformat(str(v)),
                                      it.get(f"{fld}_note")))
        for fld in ("total_budget_eur", "individual_max_eur", "individual_min_eur", "per_project_max_eur",
                    "funding_rate_pct"):
            if it.get(fld) is not None:
                setattr(rec, fld, est(float(it[fld]), it.get(f"{fld}_note")))
        if it.get("beneficiary_types"):
            rec.beneficiary_types = est(list(it["beneficiary_types"]))
        rec.deadline_text = it.get("deadline_text")
        rec.is_rolling = bool(it.get("is_rolling"))
        rec.status_reported = it.get("status_reported")
        rec.keywords = list(it.get("keywords") or [])
        rec.summary = it.get("summary")
        rec.requirements = list(it.get("requirements") or [])
        return rec
