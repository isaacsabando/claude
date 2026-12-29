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

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

from funding_radar.settings import get_settings

log = logging.getLogger("funding_radar.scheduler")


# Memoria: el proceso planificador no ejecuta las tareas él mismo. Lanza cada una como un proceso hijo
# (`funding-radar <comando>`) y espera a que acabe; así la memoria de un rastreo grande se devuelve entera al
# sistema al terminar y el contenedor `worker` se mantiene ligero entre ejecuciones. Sin límite de tiempo.

def _run(*args: str) -> None:
    from funding_radar.cli import run_isolated

    rc = run_isolated(list(args))
    if rc != 0:
        raise RuntimeError(f"`funding-radar {' '.join(args)}` terminó con código {rc}")


def job_crawl() -> None:
    _run("seed-sources")
    _run("crawl")  # cada fuente, a su vez, en su propio proceso; después envía las alertas


def job_rescore() -> None:
    _run("rescore")
    _run("match-clients")  # quita las que han cerrado y recoge cambios de configuración


def job_deadlines() -> None:
    _run("deadlines")


def job_digest() -> None:
    _run("digest")


def job_discover() -> None:
    _run("discover")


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
