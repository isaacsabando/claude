"""Notification Engine: alertas (nuevas de alta prioridad, cambios, plazos) y resumen semanal.

Las notificaciones se encolan en BD con `dedup_key` único (idempotencia) y se despachan por email (SMTP),
Slack (webhook) o, si no hay canal configurado, a fichero en data/notifications/.
Sólo informan: el sistema nunca envía solicitudes ni documentación a terceros.
"""
from __future__ import annotations

import json
import logging
import smtplib
from datetime import UTC, date, datetime, timedelta
from email.message import EmailMessage
from pathlib import Path

import httpx
from jinja2 import Environment, PackageLoader, select_autoescape
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from funding_radar.models import Call, CallVersion, Notification
from funding_radar.settings import Settings, get_settings

log = logging.getLogger(__name__)

_env = Environment(loader=PackageLoader("funding_radar", "notify/templates"),
                   autoescape=select_autoescape(["html", "j2"]))
IMPORTANT_CHANGES = {"deadline_extended", "deadline_shortened", "deadline_published", "budget_changed", "documents_changed"}


def enqueue(session: Session, kind: str, dedup_key: str, payload: dict, call_id: int | None = None,
            channel: str = "auto") -> Notification | None:
    if session.execute(select(Notification).where(Notification.dedup_key == dedup_key)).scalar_one_or_none():
        return None
    n = Notification(kind=kind, dedup_key=dedup_key, payload=payload, call_id=call_id, channel=channel)
    session.add(n)
    session.flush()
    return n


def _call_payload(call: Call) -> dict:
    return {"id": call.id, "title": call.title, "score": call.score, "priority": call.priority,
            "deadline": call.deadline.isoformat() if call.deadline else None, "official_url": call.official_url,
            "source_url": call.source_url, "funding_type": call.funding_type, "organism": call.organism,
            "annual_individual_eur": call.annual_individual_eur,
            "recommendation": (call.score_detail or {}).get("recommendation")}


def on_call_processed(session: Session, call: Call, outcome: str, changes: list[dict]) -> None:
    if call.duplicate_of_id or call.status == "closed":
        return
    if outcome == "new" and call.priority == "high":
        enqueue(session, "new_high", f"new_high:{call.id}", _call_payload(call), call.id)
    relevant = [c for c in changes if c["kind"] in IMPORTANT_CHANGES]
    if outcome == "updated" and relevant and (call.priority in ("high", "medium") or call.user_status in
                                              ("interested", "applying")):
        enqueue(session, "change", f"change:{call.id}:v{call.current_version}",
                {**_call_payload(call), "changes": relevant}, call.id)


def enqueue_deadline_alerts(session: Session, days_list: tuple[int, ...] = (14, 7, 3), today: date | None = None) -> int:
    today = today or date.today()
    count = 0
    for days in days_list:
        target = today + timedelta(days=days)
        calls = session.execute(select(Call).where(
            Call.deadline == target, Call.duplicate_of_id.is_(None),
            or_(Call.user_status.in_(("interested", "applying")), Call.priority == "high"))).scalars().all()
        for c in calls:
            if enqueue(session, "deadline", f"deadline:{c.id}:{days}", {**_call_payload(c), "days_left": days}, c.id):
                count += 1
    return count


def build_digest(session: Session, today: date | None = None, top_n: int = 15) -> dict:
    today = today or date.today()
    week_ago = datetime.now(UTC) - timedelta(days=7)
    base = and_(Call.duplicate_of_id.is_(None), Call.status.in_(("open", "forthcoming", "unknown")),
                Call.user_status != "discarded")
    top = session.execute(select(Call).where(base).order_by(Call.score.desc().nullslast()).limit(top_n)).scalars().all()
    new = session.execute(select(Call).where(base, Call.first_seen_at >= week_ago)
                          .order_by(Call.score.desc().nullslast()).limit(top_n)).scalars().all()
    soon = session.execute(select(Call).where(base, Call.deadline >= today, Call.deadline <= today + timedelta(days=21))
                           .order_by(Call.deadline).limit(top_n)).scalars().all()
    versions = session.execute(select(CallVersion).where(CallVersion.captured_at >= week_ago, CallVersion.version > 1)
                               ).scalars().all()
    changed = []
    for v in versions:
        rel = [c for c in v.changes if c["kind"] in IMPORTANT_CHANGES]
        if rel:
            changed.append({"call": _call_payload(v.call), "changes": rel})
    return {"date": today.isoformat(), "top": [_call_payload(c) for c in top], "new": [_call_payload(c) for c in new],
            "deadlines": [_call_payload(c) for c in soon], "changed": changed[:top_n]}


def render(kind: str, payload: dict) -> tuple[str, str, str]:
    """Devuelve (asunto, texto, html)."""
    if kind == "digest":
        subject = f"Funding Radar – resumen semanal {payload['date']}"
    elif kind == "new_high":
        subject = f"[Funding Radar] Nueva oportunidad prioritaria: {payload['title'][:90]}"
    elif kind == "change":
        subject = f"[Funding Radar] Cambios en: {payload['title'][:90]}"
    else:
        subject = f"[Funding Radar] Cierra en {payload.get('days_left')} días: {payload['title'][:80]}"
    html = _env.get_template(f"{'digest' if kind == 'digest' else 'alert'}.html.j2").render(kind=kind, p=payload)
    text = _env.get_template(f"{'digest' if kind == 'digest' else 'alert'}.txt.j2").render(kind=kind, p=payload)
    return subject, text, html


class Dispatcher:
    def __init__(self, settings: Settings | None = None):
        self.s = settings or get_settings()

    def channels(self) -> list[str]:
        ch = []
        if self.s.smtp_host and self.s.notify_emails:
            ch.append("email")
        if self.s.slack_webhook_url:
            ch.append("slack")
        return ch or ["file"]

    def send(self, subject: str, text: str, html: str) -> list[str]:
        used = []
        for ch in self.channels():
            if ch == "email":
                msg = EmailMessage()
                msg["Subject"], msg["From"] = subject, self.s.smtp_from or self.s.smtp_user
                msg["To"] = self.s.notify_emails
                msg.set_content(text)
                msg.add_alternative(html, subtype="html")
                with smtplib.SMTP(self.s.smtp_host, self.s.smtp_port, timeout=30) as smtp:
                    smtp.starttls()
                    if self.s.smtp_user and self.s.smtp_password:
                        smtp.login(self.s.smtp_user, self.s.smtp_password.get_secret_value())
                    smtp.send_message(msg)
            elif ch == "slack":
                httpx.post(self.s.slack_webhook_url.get_secret_value(), json={"text": f"*{subject}*\n{text[:3500]}"},
                           timeout=20).raise_for_status()
            else:
                out = Path(self.s.data_dir) / "notifications"
                out.mkdir(parents=True, exist_ok=True)
                stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
                (out / f"{stamp}.html").write_text(html, encoding="utf-8")
                (out / f"{stamp}.txt").write_text(f"{subject}\n\n{text}", encoding="utf-8")
            used.append(ch)
        return used


def dispatch_pending(session: Session, dispatcher: Dispatcher | None = None) -> int:
    dispatcher = dispatcher or Dispatcher()
    pending = session.execute(select(Notification).where(Notification.status == "pending")).scalars().all()
    sent = 0
    for n in pending:
        try:
            subject, text, html = render(n.kind, n.payload)
            n.channel = ",".join(dispatcher.send(subject, text, html))
            n.status, n.sent_at = "sent", datetime.now(UTC)
            sent += 1
        except Exception as e:
            log.exception("Error enviando notificación %s", n.id)
            n.status, n.error = "error", str(e)[:2000]
    session.flush()
    return sent


def send_weekly_digest(session: Session, dispatcher: Dispatcher | None = None, today: date | None = None) -> Notification | None:
    payload = build_digest(session, today)
    n = enqueue(session, "digest", f"digest:{payload['date']}", json.loads(json.dumps(payload, default=str)))
    if n:
        dispatch_pending(session, dispatcher)
    return n
