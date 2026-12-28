"""CLI: funding-radar <comando>. Pensada para cron/contenedores (no requiere ningún asistente abierto)."""
from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import date

from sqlalchemy import select

from funding_radar.db import session_scope


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def cmd_seed(_: argparse.Namespace) -> None:
    from funding_radar.crawler.runner import sync_sources_from_yaml

    with session_scope() as s:
        print(f"Fuentes nuevas registradas: {sync_sources_from_yaml(s)}")


def cmd_crawl(a: argparse.Namespace) -> None:
    from funding_radar.analyzer.document_analyzer import DocumentAnalyzer
    from funding_radar.crawler.runner import Pipeline
    from funding_radar.llm.base import get_provider
    from funding_radar.models import Source
    from funding_radar.notify.engine import dispatch_pending
    from funding_radar.settings import get_settings

    with session_scope() as s:
        p = Pipeline(s, analyzer=DocumentAnalyzer(get_provider(), get_settings().llm_max_input_chars))
        if a.source:
            src = s.execute(select(Source).where(Source.key == a.source)).scalar_one()
            runs = [p.run_source(src, limit=a.limit)]
        else:
            runs = p.run_due(force=a.force)
        for r in runs:
            print(json.dumps({"source_id": r.source_id, "status": r.status, "seen": r.items_seen, "new": r.items_new,
                              "updated": r.items_updated, "errors": len(r.errors)}))
        if not a.no_notify:
            print(f"Notificaciones enviadas: {dispatch_pending(s)}")


def cmd_rescore(_: argparse.Namespace) -> None:
    from funding_radar.crawler.runner import Pipeline

    with session_scope() as s:
        print(f"Oportunidades recalculadas: {Pipeline(s).rescore_all()}")


def cmd_digest(_: argparse.Namespace) -> None:
    from funding_radar.notify.engine import send_weekly_digest

    with session_scope() as s:
        n = send_weekly_digest(s)
        print("Resumen enviado" if n else "El resumen de hoy ya se había generado")


def cmd_deadlines(_: argparse.Namespace) -> None:
    from funding_radar.notify.engine import dispatch_pending, enqueue_deadline_alerts

    with session_scope() as s:
        print(f"Alertas de plazo: {enqueue_deadline_alerts(s)}; enviadas: {dispatch_pending(s)}")


def cmd_discover(a: argparse.Namespace) -> None:
    from funding_radar.discovery.source_discovery import (
        discover_by_search,
        discover_from_calls,
        get_search_provider,
    )
    from funding_radar.http.client import PoliteClient

    with session_scope() as s:
        found = discover_from_calls(s)
        print(f"Candidatas desde enlaces oficiales: {len(found)}")
        provider = get_search_provider(PoliteClient())
        if provider:
            found = discover_by_search(s, provider, date.today().year)
            print(f"Candidatas desde búsqueda web: {len(found)}")
        else:
            print("Búsqueda web desactivada (configure FR_SEARCH_PROVIDER y su clave)")


def cmd_scheduler(_: argparse.Namespace) -> None:
    from funding_radar.scheduler import run_forever

    run_forever()


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="funding-radar")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("seed-sources", help="Registra las fuentes de config/sources.yaml").set_defaults(fn=cmd_seed)
    c = sub.add_parser("crawl", help="Rastrea fuentes activas pendientes (o una concreta)")
    c.add_argument("--source")
    c.add_argument("--limit", type=int)
    c.add_argument("--force", action="store_true")
    c.add_argument("--no-notify", action="store_true")
    c.set_defaults(fn=cmd_crawl)
    sub.add_parser("rescore", help="Recalcula elegibilidad y puntuaciones").set_defaults(fn=cmd_rescore)
    sub.add_parser("digest", help="Genera y envía el resumen semanal").set_defaults(fn=cmd_digest)
    sub.add_parser("deadlines", help="Alertas de plazos próximos").set_defaults(fn=cmd_deadlines)
    sub.add_parser("discover", help="Descubre nuevas fuentes candidatas").set_defaults(fn=cmd_discover)
    sub.add_parser("scheduler", help="Ejecuta el planificador (proceso de larga duración)").set_defaults(fn=cmd_scheduler)
    a = ap.parse_args(argv)
    _setup_logging(a.verbose)
    a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
