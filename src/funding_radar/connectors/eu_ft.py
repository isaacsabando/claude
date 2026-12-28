"""Conector EU Funding & Tenders Portal (SEDIA Search API).

Interfaz verificada (nov-2026):
  POST https://api.tech.ec.europa.eu/search-api/prod/rest/search?apiKey=SEDIA&text=***&pageSize=N&pageNumber=P
  multipart: query (JSON bool/terms), languages (["en"]), sort ({"field":"sortStatus","order":"ASC"})
  type: "1"/"2" topics de subvención, "8" competitive calls (cascade funding / FSTP)
  status: 31094501 forthcoming, 31094502 open, 31094503 closed
  metadata: listas de strings (identifier, title, callTitle, deadlineDate, startDate, budgetOverview, budget, ...)
Aviso: el campo `status` puede estar desactualizado (p.ej. "open" con deadline pasado): el estado se recalcula.
"""
from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Any

from funding_radar.analyzer import rules
from funding_radar.analyzer.textutils import classify_funding_text, html_to_text, parse_iso_datetime
from funding_radar.connectors.base import Connector
from funding_radar.http.client import FetchError
from funding_radar.schemas import (
    CallRecord,
    Complexity,
    Evidence,
    ExtractionMethod,
    Fact,
    FundingType,
    OpportunityCategory,
    Participation,
    RawCall,
)

log = logging.getLogger(__name__)

STATUS = {"31094501": "forthcoming", "31094502": "open", "31094503": "closed"}
TEXT_FIELDS = ("description", "descriptionByte", "furtherInformation", "beneficiaryAdministration", "duration",
               "topicConditions", "destinationDetails")


def first(md: dict, key: str) -> Any:
    v = md.get(key)
    if isinstance(v, list):
        return v[0] if v else None
    return v


def all_values(md: dict, key: str) -> list:
    v = md.get(key)
    return v if isinstance(v, list) else ([v] if v is not None else [])


class EUFundingTendersConnector(Connector):
    name = "eu_ft"

    def _query(self) -> dict:
        cfg = self.source.config
        return {"bool": {"must": [{"terms": {"type": cfg.get("types", ["1", "2"])}},
                                  {"terms": {"status": cfg.get("statuses", ["31094501", "31094502"])}}]}}

    def fetch(self) -> Iterator[RawCall]:
        cfg = self.source.config
        page_size = int(cfg.get("page_size", 100))
        files = {
            "query": ("query.json", json.dumps(self._query()), "application/json"),
            "languages": ("languages.json", json.dumps(["en"]), "application/json"),
            "sort": ("sort.json", json.dumps({"field": "sortStatus", "order": "ASC"}), "application/json"),
        }
        seen: set[str] = set()
        for page in range(1, int(cfg.get("max_pages", 10)) + 1):
            params = {"apiKey": "SEDIA", "text": "***", "pageSize": page_size, "pageNumber": page}
            try:
                res = self.get(self.source.base_url, method="POST", params=params, files=files, ttl_s=3600,
                               check_robots=False).json()
            except FetchError as e:
                self.errors.append(f"página {page}: {e}")
                break
            results = res.get("results") or []
            for r in results:
                md = r.get("metadata") or {}
                url = r.get("url") or first(md, "url")
                if not url:
                    continue
                ext_id = url.rstrip("/").split("/")[-1]
                if ext_id in seen:
                    continue
                seen.add(ext_id)
                for k in TEXT_FIELDS:  # recorte de campos muy largos para almacenamiento
                    if k in md and isinstance(md[k], list):
                        md[k] = [str(x)[:20000] for x in md[k]]
                title = first(md, "callTitle") if first(md, "type") == "8" else first(md, "title")
                yield RawCall(source_key=self.source.key, external_id=ext_id, url=url,
                              title=title or first(md, "title") or ext_id, payload={"metadata": md, "url": url},
                              fetched_at=datetime.now(UTC))
            if len(results) < page_size or page * page_size >= int(res.get("totalResults", 0)):
                break

    # ------------------------------------------------------------------ normalización
    def normalize(self, raw: RawCall) -> CallRecord:
        md = raw.payload["metadata"]
        typ = first(md, "type")
        api_ev = lambda q=None: Evidence(source_url=raw.url, quote=q, method=ExtractionMethod.API,
                                         captured_at=raw.fetched_at)
        rec = CallRecord(source_key=raw.source_key, external_id=raw.external_id, title=raw.title, source_url=raw.url)
        rec.official_url = Fact.verified(raw.url, api_ev("url"))
        rec.country = Fact.verified("EU", api_ev("Funding & Tenders Portal"))
        rec.status_reported = STATUS.get(str(first(md, "status")), str(first(md, "status")))

        deadlines = sorted(d for d in (parse_iso_datetime(x) for x in all_values(md, "deadlineDate")) if d)
        upcoming = [d for d in deadlines if d >= date.today()]
        if deadlines:
            dl = upcoming[0] if upcoming else deadlines[-1]
            rec.deadline = Fact.verified(dl, api_ev(f"deadlineDate={all_values(md, 'deadlineDate')}"))
        od = parse_iso_datetime(first(md, "startDate"))
        if od:
            rec.open_date = Fact.verified(od, api_ev(f"startDate={first(md, 'startDate')}"))

        text = "\n".join(html_to_text(str(v)) for k in TEXT_FIELDS for v in all_values(md, k))
        rec.summary = text[:1200] if text else None
        rec.keywords = [str(x) for k in ("keywords", "crossCuttingPriorities", "tags") for x in all_values(md, k)][:40]
        text_ev = lambda q: Evidence(source_url=raw.url, quote=q[:2000], method=ExtractionMethod.PDF_RULES,
                                     captured_at=raw.fetched_at)

        if typ == "8":
            self._normalize_competitive(rec, md, text, api_ev, text_ev)
        else:
            self._normalize_topic(rec, md, text, api_ev, text_ev)

        part = rules.extract_participation(text)
        if part and not rec.participation.known:
            rec.participation = Fact.estimated(part.value, text_ev(part.quote))
        dur = rules.extract_duration_months(text)
        if dur:
            rec.duration_months = Fact.estimated(dur.value, text_ev(dur.quote))
        rate = rules.extract_funding_rate(text)
        if rate:
            rec.funding_rate_pct = Fact.estimated(rate.value, text_ev(rate.quote))
        return rec

    def _normalize_competitive(self, rec, md, text, api_ev, text_ev) -> None:
        """Cascade funding: convocatoria abierta por un proyecto UE para terceros (FSTP)."""
        acr, pname = first(md, "projectAcronym"), first(md, "projectName")
        if acr or pname:
            rec.programme = Fact.verified(" – ".join(x for x in (acr, pname) if x), api_ev("projectAcronym/projectName"))
            rec.organism = Fact.verified(f"Consorcio {acr or pname} (proyecto UE)", api_ev("projectAcronym"))
        rec.category = Fact.verified(OpportunityCategory.CASCADE_FSTP, api_ev("type=8 (competitive call)"))
        ft, kw = classify_funding_text(text[:4000] or rec.title)
        if ft in (FundingType.PRIZE, FundingType.MIXED):
            rec.funding_type = Fact.estimated(ft, text_ev(f"texto contiene «{kw}»"))
        else:
            rec.funding_type = Fact.estimated(FundingType.GRANT, api_ev("type=8"),
                                              note="Apoyo financiero a terceros (FSTP); comprobar modalidad en las bases")
        budget = first(md, "budget")
        if budget:
            try:
                rec.total_budget_eur = Fact.verified(float(budget), api_ev(f"budget={budget}"),
                                                     note="Presupuesto total de la convocatoria en cascada")
            except ValueError:
                pass
        amounts = rules.extract_amounts(text)
        if "individual_max" in amounts:
            h = amounts["individual_max"]
            rec.individual_max_eur = Fact.estimated(float(h.value), text_ev(h.quote), note=f"regla: «{h.cue}»")
        rec.admin_complexity = Fact.estimated(Complexity.LOW, api_ev("type=8"),
                                              note="Las convocatorias FSTP suelen tener solicitud simplificada")
        rec.eligible_countries = Fact.estimated(["EU", "HE-associated"], api_ev("FSTP de programa UE"),
                                                note="Habitual en FSTP; verificar en las bases")

    def _normalize_topic(self, rec, md, text, api_ev, text_ev) -> None:
        call_id, call_title = first(md, "callIdentifier"), first(md, "callTitle")
        if call_id or call_title:
            rec.programme = Fact.verified(f"{call_id or ''} {call_title or ''}".strip(), api_ev("callIdentifier/callTitle"))
        rec.organism = Fact.verified("Comisión Europea / agencia ejecutiva", api_ev("Funding & Tenders Portal"))
        actions = " ".join(str(x) for x in all_values(md, "typesOfAction"))
        an = actions.lower()
        if "prize" in an:
            rec.funding_type = Fact.verified(FundingType.PRIZE, api_ev(f"typesOfAction={actions}"))
            rec.category = Fact.verified(OpportunityCategory.PRIZE_COMPETITION, api_ev(f"typesOfAction={actions}"))
        elif "pcp" in an or "ppi" in an or "procurement" in an:
            rec.funding_type = Fact.verified(FundingType.GRANT, api_ev(f"typesOfAction={actions}"))
            rec.category = Fact.verified(OpportunityCategory.INNOVATIVE_PROCUREMENT, api_ev(f"typesOfAction={actions}"))
        else:
            rec.funding_type = Fact.verified(FundingType.GRANT, api_ev(f"type={first(md, 'type')} (grant topic)"))
            rec.category = Fact.verified(OpportunityCategory.RDI_CALL, api_ev(f"typesOfAction={actions}"))

        # Participación: estimación por tipo de acción (verificar siempre en topicConditions)
        if "eic accelerator" in an or "sme instrument" in an:
            rec.participation = Fact.estimated(Participation.INDIVIDUAL, api_ev(f"typesOfAction={actions}"))
            rec.admin_complexity = Fact.estimated(Complexity.HIGH, api_ev(f"typesOfAction={actions}"))
        elif any(k in an for k in ("research and innovation", "innovation action", "coordination and support")):
            rec.participation = Fact.estimated(Participation.CONSORTIUM_REQUIRED, api_ev(f"typesOfAction={actions}"),
                                               note="RIA/IA suelen requerir ≥3 entidades de 3 países; CSA varía")
            rec.admin_complexity = Fact.estimated(Complexity.HIGH, api_ev(f"typesOfAction={actions}"))
        else:
            rec.admin_complexity = Fact.estimated(Complexity.HIGH, api_ev(f"typesOfAction={actions}"),
                                                  note="Propuestas UE de gestión directa: complejidad alta por defecto")

        bo = first(md, "budgetOverview")
        try:
            overview = json.loads(bo) if bo else None
        except (TypeError, ValueError):
            overview = None
        ident = first(md, "identifier") or ""
        if overview:
            total, max_contrib, grants = 0.0, None, None
            for actions_list in (overview.get("budgetTopicActionMap") or {}).values():
                for a in actions_list:
                    if not str(a.get("action", "")).startswith(ident):
                        continue
                    total += sum(float(v) for v in (a.get("budgetYearMap") or {}).values() if v)
                    if a.get("maxContribution"):
                        max_contrib = float(a["maxContribution"])
                    grants = a.get("expectedGrants") or grants
            if total:
                rec.total_budget_eur = Fact.verified(total, api_ev(f"budgetOverview (acciones {ident})"),
                                                     note="Presupuesto total del topic")
            if max_contrib:
                q = f"maxContribution={max_contrib:.0f} por proyecto; expectedGrants={grants}"
                rec.requirements.append(f"Contribución UE máxima por PROYECTO: {max_contrib:,.0f} € ({grants} proyectos esperados)")
                if rec.participation.value == Participation.INDIVIDUAL:
                    rec.individual_max_eur = Fact.estimated(max_contrib, api_ev(q), note="Proyecto mono-beneficiario")
                else:
                    # La parte individual se estima en el scorer usando default_consortium_size (configurable).
                    rec.individual_max_eur = Fact.unknown(note=f"Sólo se conoce el máximo por proyecto ({q})")
                rec.per_project_max_eur = Fact.verified(max_contrib, api_ev(q))
