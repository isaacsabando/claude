"""Conector Cascade Funding Hub (cascadefunding.eu) – agregador privado.

Interfaz verificada (nov-2026): WordPress REST API pública
  GET /wp-json/wp/v2/posts?categories=10&per_page=N&page=P&_fields=id,date,modified,link,title,content
  (categoría 10 = 'open-calls'; también hay RSS en /feed/). robots.txt sólo excluye /wp-admin/.

Al ser fuente NO oficial, todos los datos se marcan como `estimated` y la oportunidad como `lead_only`
hasta que se vincule con la convocatoria oficial (Deduplication Engine / revisión manual).
Se almacena el mínimo necesario (metadatos, cifras clave y enlaces), no el artículo completo.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from urllib.parse import urlparse

from funding_radar.analyzer import rules
from funding_radar.analyzer.textutils import classify_funding_text, html_links, html_to_text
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
    RawCall,
)

NON_CALL_TITLES = re.compile(r"webinar|info ?day|session #|opportunities\s*[–-]|featured partner|podcast|report|"
                             r"newsletter|interview|recap", re.IGNORECASE)
SKIP_DOMAINS = ("cascadefunding.eu", "sploro", "linkedin.com", "twitter.com", "x.com", "facebook.com",
                "youtube.com", "instagram.com", "zoom.us", "eventbrite", "mailchimp", "bit.ly")
APPLY_HINT = re.compile(r"apply|open call|call|guidelines|official|website|more info|portal|submit|here", re.IGNORECASE)


def pick_official_link(content_html: str) -> str | None:
    candidates = []
    for href, label in html_links(content_html):
        host = urlparse(href).netloc.lower()
        if not host or any(d in host for d in SKIP_DOMAINS):
            continue
        candidates.append((0 if APPLY_HINT.search(label or "") else 1, href))
    return sorted(candidates)[0][1] if candidates else None


class CascadeHubConnector(Connector):
    name = "cascade_hub"

    def fetch(self) -> Iterator[RawCall]:
        cfg = self.source.config
        url = self.source.base_url.rstrip("/") + "/wp-json/wp/v2/posts"
        for page in range(1, int(cfg.get("max_pages", 3)) + 1):
            params = {"categories": cfg.get("category_id", 10), "per_page": cfg.get("per_page", 20), "page": page,
                      "_fields": "id,date,modified,link,title,content"}
            try:
                posts = self.get(url, params=params, ttl_s=6 * 3600).json()
            except FetchError as e:
                if e.status == 400:  # WordPress devuelve 400 al pasar de la última página
                    break
                self.errors.append(f"página {page}: {e}")
                break
            if not posts:
                break
            for p in posts:
                title = html_to_text(p.get("title", {}).get("rendered", ""))
                if NON_CALL_TITLES.search(title):
                    continue
                content = p.get("content", {}).get("rendered", "")
                text = html_to_text(content)
                yield RawCall(
                    source_key=self.source.key, external_id=str(p["id"]), url=p["link"], title=title,
                    payload={"id": p["id"], "date": p.get("date"), "modified": p.get("modified"), "link": p["link"],
                             "official_link": pick_official_link(content)},
                    text=text[:15000], fetched_at=datetime.now(UTC),
                )

    def normalize(self, raw: RawCall) -> CallRecord:
        text = raw.text or ""
        ev = lambda q: Evidence(source_url=raw.url, quote=(q or "")[:2000], method=ExtractionMethod.HTML,
                                captured_at=raw.fetched_at)
        rec = CallRecord(source_key=raw.source_key, external_id=raw.external_id, title=raw.title,
                         source_url=raw.url, lead_only=True)
        note = "Dato de agregador no oficial: verificar en la convocatoria oficial"
        if raw.payload.get("official_link"):
            rec.official_url = Fact.estimated(raw.payload["official_link"], ev("enlace externo del artículo"), note=note)
        rec.country = Fact.estimated("EU", ev("Cascade Funding Hub"), note=note)
        rec.category = Fact.estimated(OpportunityCategory.CASCADE_FSTP, ev("categoría open-calls"), note=note)
        ft, kw = classify_funding_text(text[:3000])
        rec.funding_type = Fact.estimated(ft if ft != FundingType.UNKNOWN else FundingType.GRANT,
                                          ev(f"texto: «{kw}»" if kw else "categoría open-calls"), note=note)
        amounts = rules.extract_amounts(text)
        if "individual_max" in amounts:
            h = amounts["individual_max"]
            rec.individual_max_eur = Fact.estimated(float(h.value), ev(h.quote), note=note)
        if "total_budget" in amounts:
            h = amounts["total_budget"]
            rec.total_budget_eur = Fact.estimated(float(h.value), ev(h.quote), note=note)
        dl = rules.extract_deadline(text)
        if dl:
            rec.deadline = Fact.estimated(dl.value, ev(dl.quote), note=note)
        part = rules.extract_participation(text)
        if part:
            rec.participation = Fact.estimated(part.value, ev(part.quote), note=note)
        rec.admin_complexity = Fact.estimated(Complexity.LOW, ev("convocatoria FSTP"), note="Habitual en FSTP")
        rec.summary = text[:800]
        return rec

