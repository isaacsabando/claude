"""Source Discovery: descubre organizaciones, programas y webs de convocatorias nuevas.

Dos vías:
 1. Búsqueda web (es/en) con un proveedor configurable (Brave Search API, SerpAPI). Requiere clave.
 2. Minería interna: dominios de las URLs oficiales de las oportunidades ya capturadas (p.ej. webs de
    proyectos UE que publican open calls) que todavía no están en el registro.
Las fuentes descubiertas se registran como `candidate`: nunca se rastrean hasta que una persona las
aprueba (y revisa sus condiciones de uso) mediante la API/dashboard.
"""
from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from collections import Counter
from dataclasses import dataclass
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from funding_radar.analyzer.textutils import normalize
from funding_radar.http.client import FetchError, PoliteClient
from funding_radar.models import Call, Source
from funding_radar.settings import Settings, get_settings

log = logging.getLogger(__name__)

QUERIES = {
    "es": [
        "convocatoria ayudas pymes innovación digital {year}",
        "subvenciones I+D empresas tecnológicas convocatoria abierta {year}",
        "compra pública innovadora consulta preliminar mercado {year}",
        "programa aceleración startups convocatoria {year} España",
        "retos tecnológicos pilotos remunerados empresas {year}",
        "premios innovación empresas tecnológicas {year} convocatoria",
    ],
    "en": [
        "open call SMEs cascade funding {year}",
        "financial support to third parties open call {year} AI",
        "FSTP open call startups pilots {year}",
        "EU funded project open call SMEs digital innovation {year}",
        "paid pilot program startups open call {year} Europe",
        "accelerator programme open call deep tech {year} equity-free",
    ],
}
RELEVANCE_TERMS = ["convocatoria", "subvencion", "ayuda", "open call", "cascade", "fstp", "third parties", "grant",
                   "funding", "pilot", "piloto", "challenge", "reto", "accelerat", "acelera", "premio", "prize",
                   "compra publica", "procurement", "sme", "pyme", "startup"]
IGNORE_DOMAINS = {"linkedin.com", "twitter.com", "x.com", "facebook.com", "youtube.com", "wikipedia.org",
                  "google.com", "medium.com", "instagram.com", "reddit.com", "t.co", "bit.ly"}


@dataclass
class SearchResult:
    url: str
    title: str
    snippet: str
    query: str
    lang: str


class SearchProvider(ABC):
    @abstractmethod
    def search(self, query: str, lang: str, count: int = 10) -> list[SearchResult]: ...


class BraveSearch(SearchProvider):
    API = "https://api.search.brave.com/res/v1/web/search"

    def __init__(self, client: PoliteClient, key: str):
        self.client, self.key = client, key

    def search(self, query: str, lang: str, count: int = 10) -> list[SearchResult]:
        # PoliteClient no admite cabeceras por petición: usamos su cliente httpx subyacente con rate limit.
        self.client.limiter.wait("api.search.brave.com")
        r = self.client._client.get(self.API, params={"q": query, "count": count, "search_lang": lang},
                                    headers={"X-Subscription-Token": self.key, "Accept": "application/json"})
        r.raise_for_status()
        return [SearchResult(x["url"], x.get("title", ""), x.get("description", ""), query, lang)
                for x in r.json().get("web", {}).get("results", [])]


class SerpApiSearch(SearchProvider):
    API = "https://serpapi.com/search.json"

    def __init__(self, client: PoliteClient, key: str):
        self.client, self.key = client, key

    def search(self, query: str, lang: str, count: int = 10) -> list[SearchResult]:
        res = self.client.fetch(self.API, params={"q": query, "hl": lang, "num": count, "api_key": self.key},
                                check_robots=False, ttl_s=24 * 3600).json()
        return [SearchResult(x["link"], x.get("title", ""), x.get("snippet", ""), query, lang)
                for x in res.get("organic_results", [])]


def get_search_provider(client: PoliteClient, s: Settings | None = None) -> SearchProvider | None:
    s = s or get_settings()
    if s.search_provider == "brave" and s.brave_api_key:
        return BraveSearch(client, s.brave_api_key.get_secret_value())
    if s.search_provider == "serpapi" and s.serpapi_api_key:
        return SerpApiSearch(client, s.serpapi_api_key.get_secret_value())
    return None


def domain(url: str) -> str:
    host = urlparse(url).netloc.lower()
    return host.removeprefix("www.")


def relevance(title: str, snippet: str) -> float:
    t = normalize(f"{title} {snippet}")
    hits = sum(1 for term in RELEVANCE_TERMS if term in t)
    return min(1.0, hits / 4)


def known_domains(session: Session) -> set[str]:
    return {domain(s.base_url) for s in session.execute(select(Source)).scalars()}


def _register(session: Session, url: str, name: str, discovered_by: str, evidence: dict, score: float) -> Source | None:
    d = domain(url)
    if not d or any(d == x or d.endswith("." + x) for x in IGNORE_DOMAINS) or d in known_domains(session):
        return None
    key = d.replace(".", "_").replace("-", "_")[:60]
    if session.execute(select(Source).where(Source.key == key)).scalar_one_or_none():
        return None
    src = Source(key=key, name=name[:250] or d, base_url=f"https://{urlparse(url).netloc}", method="html",
                 reliability="official", jurisdiction="?", tier=4, status="candidate", discovered_by=discovered_by,
                 discovery_evidence=evidence, relevance_score=score, check_every_hours=72)
    session.add(src)
    session.flush()
    return src


def discover_by_search(session: Session, provider: SearchProvider, year: int, min_relevance: float = 0.5,
                       per_query: int = 10) -> list[Source]:
    created: list[Source] = []
    for lang, queries in QUERIES.items():
        for q in queries:
            query = q.format(year=year)
            try:
                results = provider.search(query, lang, per_query)
            except (FetchError, Exception) as e:  # noqa: BLE001 - un fallo de búsqueda no detiene el resto
                log.warning("Búsqueda fallida '%s': %s", query, e)
                continue
            for r in results:
                score = relevance(r.title, r.snippet)
                if score < min_relevance:
                    continue
                src = _register(session, r.url, r.title, f"discovery:search:{lang}",
                                {"url": r.url, "title": r.title, "snippet": r.snippet[:500], "query": query}, score)
                if src:
                    created.append(src)
    return created


def discover_from_calls(session: Session, min_occurrences: int = 1) -> list[Source]:
    """Registra como candidatos los dominios oficiales que aparecen en oportunidades capturadas."""
    urls = session.execute(select(Call.official_url, Call.title).where(Call.official_url.is_not(None))).all()
    counts = Counter(domain(u) for u, _ in urls)
    created: list[Source] = []
    for url, title in urls:
        d = domain(url)
        if counts[d] < min_occurrences:
            continue
        src = _register(session, url, d, "discovery:official_links",
                        {"url": url, "example_call": title[:200], "occurrences": counts[d]}, 0.6)
        if src:
            created.append(src)
    return created
