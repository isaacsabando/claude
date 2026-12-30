"""Conector BDNS (Sistema Nacional de Publicidad de Subvenciones y Ayudas Públicas).

Interfaz oficial verificada (OpenAPI en /bdnstrans/estaticos/doc/snpsap-api.json):
  GET /api/convocatorias/busqueda   page,pageSize,order,direccion,vpd,descripcion,fechaDesde,fechaHasta(dd/mm/aaaa),
                                    tiposBeneficiario,finalidad,instrumentos,regiones,organos,tipoAdministracion...
  GET /api/convocatorias?numConv=N&vpd=GE        detalle
  GET /api/convocatorias/documentos?idDocumento=ID   descarga de documento (PDF/DOCX)
Condiciones de reutilización: https://www.infosubvenciones.es/bdnstrans/GE/es/avisolegal
(la AGE puede restringir el acceso ante uso abusivo: se usa ritmo bajo y caché).
"""
from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta

from funding_radar.analyzer.textutils import classify_category, classify_funding_text, parse_date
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

log = logging.getLogger(__name__)

PUBLIC_PAGE = "https://www.infosubvenciones.es/bdnstrans/GE/es/convocatorias/{num}"

INSTRUMENT_MAP = {
    "SUBVENCION": FundingType.GRANT,
    "PRESTAMO": FundingType.LOAN,
    "GARANTIA": FundingType.GUARANTEE,
    "VENTAJA FISCAL": FundingType.TAX_INCENTIVE,
    "APORTACION DE FINANCIACION RIESGO": FundingType.EQUITY,
}


def _norm(s: str) -> str:
    from funding_radar.analyzer.textutils import normalize

    return normalize(s).upper().strip()


# Concesiones directas a un beneficiario concreto (nominativas): no son oportunidades abiertas.
NOMINATIVE = re.compile(
    r"nominativa|a favor de|aportacion (al|a la)\b|\b(a|al) (la )?(fundacion|asociacion|federacion|entidad|sociedad|consorcio|ayuntamiento|"
    r"comunidad autonoma|universidad|camara|confederacion|instituto|centro|festival|empresa comun)\b|"
    r"real decreto .* concesion directa|transferencia (nominativa|corriente|correspondiente)", re.I)


def is_open_line(det: dict) -> bool:
    """Línea de ayuda permanente con solicitud abierta (p. ej. Proyectos de I+D o LIC del CDTI).

    En la BDNS figuran como «concesión directa - instrumental» porque no hay concurrencia competitiva, pero
    admiten solicitudes de cualquier empresa mientras están abiertas. Se distinguen de las nominativas
    (subvención a una entidad concreta) por el indicador `abierto` y por el título."""
    from funding_radar.analyzer.textutils import normalize

    tipo = normalize(det.get("tipoConvocatoria") or "")
    has_end = bool(parse_date(det.get("fechaFinSolicitud")) or _text_date(det.get("textFin")))
    return bool(det.get("abierto")) and "concesion directa" in tipo and not has_end \
        and not NOMINATIVE.search(normalize(det.get("descripcion") or ""))


def _text_date(text: str | None) -> date | None:
    """Fecha absoluta escrita en el plazo de texto («31 de diciembre de 2026», «01/04/2028»); None si es relativo."""
    t = (text or "").strip()
    return parse_date(t) if t[:1].isdigit() else None


def edition_key(title: str) -> str:
    """Título sin años ni fechas, para reconocer ediciones sucesivas de la misma línea."""
    from funding_radar.analyzer.textutils import normalize

    t = normalize(title)
    t = re.sub(r"\b(19|20)\d{2}\b", " ", t)
    t = re.sub(r"\b(industrial|tecnologico|innovacion|e p e|epe)\b", " ", t)  # cambios de nombre del CDTI
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", t).split())


class BDNSConnector(Connector):
    name = "bdns"

    def _api(self, path: str) -> str:
        return self.source.base_url.rstrip("/") + path

    def search(self, *, since: date, until: date, purpose: int | None) -> Iterator[dict]:
        cfg = self.source.config
        page_size = int(cfg.get("page_size", 50))
        for page in range(int(cfg.get("max_pages", 20))):
            params = {
                "page": page, "pageSize": page_size, "vpd": "GE",
                "order": "fechaRecepcion", "direccion": "desc",
                "fechaDesde": since.strftime("%d/%m/%Y"), "fechaHasta": until.strftime("%d/%m/%Y"),
            }
            if cfg.get("beneficiary_type_ids"):
                params["tiposBeneficiario"] = ",".join(str(x) for x in cfg["beneficiary_type_ids"])
            if purpose is not None:
                params["finalidad"] = purpose
            if cfg.get("organ_ids"):  # órganos convocantes concretos (la API no incluye los dependientes del padre)
                params["organos"] = ",".join(str(x) for x in cfg["organ_ids"])
            if cfg.get("admin_type"):  # C = Estado, A = comunidad autónoma, L = local, O = otros
                params["tipoAdministracion"] = cfg["admin_type"]
            res = self.get(self._api("/convocatorias/busqueda"), params=params, ttl_s=3600).json()
            yield from res.get("content", [])
            if res.get("last", True):
                break

    def detail(self, num: str) -> tuple[dict, str]:
        url = self._api("/convocatorias")
        r = self.get(url, params={"numConv": num, "vpd": "GE"})
        return r.json(), f"{url}?numConv={num}&vpd=GE"

    def document_url(self, doc_id: int) -> str:
        return self._api(f"/convocatorias/documentos?idDocumento={doc_id}")

    def fetch(self) -> Iterator[RawCall]:
        cfg = self.source.config
        until = date.today()
        since = until - timedelta(days=int(cfg.get("lookback_days", 21)))
        purposes = cfg.get("purpose_ids") or [None]
        seen: set[str] = set()
        editions: list[str] = []
        for purpose in purposes:
            try:
                items = list(self.search(since=since, until=until, purpose=purpose))
            except FetchError as e:
                self.errors.append(f"búsqueda finalidad={purpose}: {e}")
                continue
            if cfg.get("latest_edition_only"):  # la BDNS deja abiertas ediciones antiguas ya sustituidas
                items.sort(key=lambda x: x.get("fechaRecepcion") or "", reverse=True)
            for item in items:
                num = str(item.get("numeroConvocatoria"))
                if num in seen:
                    continue
                seen.add(num)
                if cfg.get("latest_edition_only"):
                    from rapidfuzz import fuzz

                    k = edition_key(item.get("descripcion") or "")
                    if any(fuzz.token_sort_ratio(k, e) >= 92 for e in editions):
                        continue
                payload = {"search": item}
                url = PUBLIC_PAGE.format(num=num)
                if cfg.get("fetch_detail", True):
                    try:
                        det, api_url = self.detail(num)
                        det.pop("advertencia", None)
                        payload["detail"] = det
                        payload["detail_api_url"] = api_url
                    except FetchError as e:
                        self.errors.append(f"detalle {num}: {e}")
                det = payload.get("detail") or {}
                if cfg.get("only_open") and not self._still_open(det, until, cfg):
                    continue
                if cfg.get("latest_edition_only"):
                    editions.append(edition_key(item.get("descripcion") or ""))
                docs = [
                    {"id": d["id"], "name": d.get("nombreFic"), "description": d.get("descripcion"),
                     "url": self.document_url(d["id"]), "published": d.get("datPublicacion")}
                    for d in payload.get("detail", {}).get("documentos", []) or []
                ]
                yield RawCall(source_key=self.source.key, external_id=num, url=url,
                              title=item.get("descripcion") or "", payload=payload,
                              fetched_at=datetime.now(UTC), document_refs=docs)

    @staticmethod
    def _still_open(det: dict, today: date, cfg: dict) -> bool:
        """¿Sigue admitiendo solicitudes? Fecha fin futura, o marcada abierta en la BDNS, o plazo en texto
        reciente (p. ej. «un mes desde la publicación»: se conserva si se publicó hace poco)."""
        if not det:
            return False
        published = parse_date(det.get("fechaRecepcion"))
        fin = parse_date(det.get("fechaFinSolicitud")) or _text_date(det.get("textFin"))
        if fin:
            return fin >= today
        if det.get("abierto"):
            max_age = cfg.get("open_lines_max_age_days")
            return not (max_age and published and (today - published).days > int(max_age))
        if det.get("textFin") and published:
            return (today - published).days <= int(cfg.get("text_deadline_keep_days", 100))
        return False

    def normalize(self, raw: RawCall) -> CallRecord:
        det = raw.payload.get("detail") or {}
        srch = raw.payload.get("search") or {}
        api_url = raw.payload.get("detail_api_url") or raw.url
        now = raw.fetched_at

        def ev(quote: str | None = None) -> Evidence:
            return Evidence(source_url=api_url, quote=quote, method=ExtractionMethod.API, captured_at=now)

        title = det.get("descripcion") or srch.get("descripcion") or raw.title
        rec = CallRecord(source_key=raw.source_key, external_id=raw.external_id, title=title, source_url=raw.url)

        organo = det.get("organo") or {k: srch.get(k) for k in ("nivel1", "nivel2", "nivel3")}
        org_name = " / ".join(x.strip() for x in (organo.get("nivel3"), organo.get("nivel2")) if x)
        if org_name:
            rec.organism = Fact.verified(org_name, ev(f"organo={organo}"))
        rec.country = Fact.verified("ES", ev("BDNS (España)"))
        if det.get("sedeElectronica"):
            rec.official_url = Fact.verified(det["sedeElectronica"], ev("sedeElectronica"))
        else:
            rec.official_url = Fact.verified(raw.url, ev("Ficha BDNS"))
        if det.get("urlBasesReguladoras"):
            rec.programme = Fact.verified(det.get("descripcionBasesReguladoras") or det["urlBasesReguladoras"],
                                          ev(f"urlBasesReguladoras={det['urlBasesReguladoras']}"))

        regions = [r["descripcion"] for r in det.get("regiones") or [] if r.get("descripcion")]
        if regions:
            rec.regions = Fact.verified(regions, ev(f"regiones={regions}"))
        btypes = [b["descripcion"] for b in det.get("tiposBeneficiarios") or [] if b.get("descripcion")]
        if btypes:
            rec.beneficiary_types = Fact.verified(btypes, ev(f"tiposBeneficiarios={btypes}"))

        instruments = [i["descripcion"].strip() for i in det.get("instrumentos") or [] if i.get("descripcion")]
        ftypes = {v for i in instruments for k, v in INSTRUMENT_MAP.items() if _norm(i).startswith(k)}
        if len(ftypes) == 1:
            ft = ftypes.pop()
            # El instrumento "subvención" incluye premios en metálico: se afina por el título (estimado).
            text_type, kw = classify_funding_text(title)
            if ft == FundingType.GRANT and text_type in (FundingType.PRIZE, FundingType.MIXED):
                rec.funding_type = Fact.estimated(text_type, ev(f"instrumentos={instruments}; título: «{kw}»"),
                                                  note="Instrumento BDNS=subvención; el título menciona premios")
            else:
                rec.funding_type = Fact.verified(ft, ev(f"instrumentos={instruments}"))
        elif len(ftypes) > 1:
            rec.funding_type = Fact.verified(FundingType.MIXED, ev(f"instrumentos={instruments}"))
        else:
            ft, kw = classify_funding_text(title)
            if ft != FundingType.UNKNOWN:
                rec.funding_type = Fact.estimated(ft, ev(f"título contiene «{kw}»"))

        cat = classify_category(f"{title} {det.get('descripcionFinalidad') or ''}")
        rec.category = Fact.estimated(cat, ev(f"finalidad={det.get('descripcionFinalidad')}"),
                                      note="Clasificación heurística por título y finalidad")

        od, dl = parse_date(det.get("fechaInicioSolicitud")), parse_date(det.get("fechaFinSolicitud"))
        if not dl and _text_date(det.get("textFin")):  # p. ej. «31 de diciembre de 2026 a las 14:00»
            dl = _text_date(det.get("textFin"))
            rec.deadline = Fact.verified(dl, ev(f"textFin={det.get('textFin')}"))
            rec.deadline_text = det.get("textFin").strip()
        if od:
            rec.open_date = Fact.verified(od, ev(f"fechaInicioSolicitud={det.get('fechaInicioSolicitud')}"))
        if dl and not rec.deadline.known:
            rec.deadline = Fact.verified(dl, ev(f"fechaFinSolicitud={det.get('fechaFinSolicitud')}"))
        elif not dl:
            rec.deadline_text = (det.get("textFin") or "").strip() or None
        rec.status_reported = "open" if det.get("abierto") else ("closed?" if det else None)

        if det.get("presupuestoTotal") is not None:
            rec.total_budget_eur = Fact.verified(float(det["presupuestoTotal"]),
                                                 ev(f"presupuestoTotal={det['presupuestoTotal']}"),
                                                 note="Dotación total de la convocatoria (no importe por beneficiario)")

        tipo = (det.get("tipoConvocatoria") or "").lower()
        if is_open_line(det):
            rec.is_rolling = True
            rec.requirements.append("Línea de ayuda abierta de forma permanente: admite solicitudes durante todo el año "
                                    f"(BDNS: abierta; tipo «{det.get('tipoConvocatoria')}»)")
        elif "concesión directa" in tipo or "concesion directa" in tipo:
            rec.requirements.append(f"Tipo de convocatoria: {det.get('tipoConvocatoria')} (concesión directa)")
        if tipo:
            # Concurrencia competitiva en BDNS: complejidad media por defecto (estimada).
            rec.admin_complexity = Fact.estimated(Complexity.MEDIUM, ev(f"tipoConvocatoria={det.get('tipoConvocatoria')}"),
                                                  note="Por defecto; se afina con el análisis de las bases")
        rec.keywords = [s["descripcion"] for s in det.get("sectores") or [] if s.get("descripcion")]
        if det.get("descripcionFinalidad"):
            rec.keywords.append(det["descripcionFinalidad"])
        if det.get("mrr"):
            rec.keywords.append("MRR / NextGenerationEU")
        rec.documents = raw.document_refs
        if rec.category.value == OpportunityCategory.PUBLIC_GRANT and rec.funding_type.value == FundingType.LOAN:
            rec.category = Fact.estimated(OpportunityCategory.LOAN_PROGRAMME, ev("instrumento préstamo"))
        return rec
