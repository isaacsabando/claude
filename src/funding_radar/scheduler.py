"""Planificador autónomo (contenedor `worker`). Independiente de cualquier asistente o sesión interactiva.

Tareas (cron configurable por variables de entorno FR_*_CRON, zona horaria FR_SCHEDULER_TIMEZONE):
- crawl:      rastreo de fuentes activas cuya frecuencia ha vencido + envío de alertas.
- rescore:    recálculo diario (los plazos cambian el estado y la puntuación con el tiempo).
- deadlines:  alertas de cierre próximo.
- digest:     resumen semanal.
- discover:   descubrimiento semanal de fuentes candidatas.
"""
from __future__ import annotations

import logging
from datetime import date

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

from funding_radar.db import session_scope
from funding_radar.settings import get_settings

log = logging.getLogger("funding_radar.scheduler")


def job_crawl() -> None:
    from funding_radar.analyzer.document_analyzer import DocumentAnalyzer
    from funding_radar.crawler.runner import Pipeline, sync_sources_from_yaml
    from funding_radar.llm.base import get_provider
    from funding_radar.notify.engine import dispatch_pending

    with session_scope() as s:
        sync_sources_from_yaml(s)
        p = Pipeline(s, analyzer=DocumentAnalyzer(get_provider(), get_settings().llm_max_input_chars))
        for r in p.run_due():
            log.info("crawl source=%s status=%s seen=%s new=%s updated=%s errors=%s", r.source_id, r.status,
                     r.items_seen, r.items_new, r.items_updated, len(r.errors))
        dispatch_pending(s)


def job_rescore() -> None:
    from funding_radar.crawler.runner import Pipeline

    with session_scope() as s:
        log.info("rescore: %s", Pipeline(s).rescore_all())


def job_deadlines() -> None:
    from funding_radar.notify.engine import dispatch_pending, enqueue_deadline_alerts

    with session_scope() as s:
        enqueue_deadline_alerts(s)
        dispatch_pending(s)


def job_digest() -> None:
    from funding_radar.notify.engine import send_weekly_digest

    with session_scope() as s:
        send_weekly_digest(s)


def job_discover() -> None:
    from funding_radar.discovery.source_discovery import (
        discover_by_search,
        discover_from_calls,
        get_search_provider,
    )
    from funding_radar.http.client import PoliteClient

    with session_scope() as s:
        discover_from_calls(s)
        provider = get_search_provider(PoliteClient())
        if provider:
            discover_by_search(s, provider, date.today().year)


def _safe(fn):
    def wrapper():
        try:
            fn()
        except Exception:
            log.exception("Tarea %s fallida", fn.__name__)
    wrapper.__name__ = fn.__name__
    return wrapper


def build_scheduler() -> BlockingScheduler:
    s = get_settings()
    tz = s.scheduler_timezone
    sched = BlockingScheduler(timezone=tz, job_defaults={"coalesce": True, "max_instances": 1,
                                                         "misfire_grace_time": 3600})
    sched.add_job(_safe(job_crawl), CronTrigger.from_crontab(s.crawl_cron, timezone=tz), id="crawl", name="crawl")
    sched.add_job(_safe(job_rescore), CronTrigger.from_crontab("15 5 * * *", timezone=tz), id="rescore", name="rescore")
    sched.add_job(_safe(job_deadlines), CronTrigger.from_crontab(s.deadline_alert_cron, timezone=tz), id="deadlines", name="deadlines")
    sched.add_job(_safe(job_digest), CronTrigger.from_crontab(s.digest_cron, timezone=tz), id="digest", name="digest")
    sched.add_job(_safe(job_discover), CronTrigger.from_crontab("0 4 * * sun", timezone=tz), id="discover", name="discover")
    return sched


def run_forever() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    sched = build_scheduler()
    log.info("Planificador iniciado: %s", [(j.id, str(j.trigger)) for j in sched.get_jobs()])
    sched.start()
