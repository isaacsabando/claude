"""Modelo de datos relacional (SQLAlchemy 2.x).

JSON se mapea a JSONB en PostgreSQL y a JSON en SQLite (pruebas).
"""
from __future__ import annotations

from datetime import UTC, date, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

JSONType = JSON().with_variant(JSONB(), "postgresql")


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class Source(Base):
    """Source Registry: cada fuente vigilada (o candidata descubierta automáticamente)."""

    __tablename__ = "sources"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(255))
    base_url: Mapped[str] = mapped_column(String(1024))
    method: Mapped[str] = mapped_column(String(20))  # api|rss|html|playwright|wp_rest|manual
    connector: Mapped[str | None] = mapped_column(String(64))  # nombre del conector implementado
    reliability: Mapped[str] = mapped_column(String(32), default="official")
    jurisdiction: Mapped[str] = mapped_column(String(16), default="ES")
    tier: Mapped[int] = mapped_column(Integer, default=3)  # fase del roadmap (1 = MVP)
    status: Mapped[str] = mapped_column(String(16), default="candidate")
    check_every_hours: Mapped[int] = mapped_column(Integer, default=24)
    min_interval_s: Mapped[float | None] = mapped_column(Float)
    terms_url: Mapped[str | None] = mapped_column(String(1024))
    terms_reviewed: Mapped[bool] = mapped_column(Boolean, default=False)
    notes: Mapped[str | None] = mapped_column(Text)
    config: Mapped[dict] = mapped_column(JSONType, default=dict)
    discovered_by: Mapped[str | None] = mapped_column(String(64))  # seed | discovery:<query>
    discovery_evidence: Mapped[dict | None] = mapped_column(JSONType)
    relevance_score: Mapped[float | None] = mapped_column(Float)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    calls: Mapped[list[Call]] = relationship(back_populates="source")


class CrawlRun(Base):
    __tablename__ = "crawl_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), default="running")  # running|ok|partial|error
    items_seen: Mapped[int] = mapped_column(Integer, default=0)
    items_new: Mapped[int] = mapped_column(Integer, default=0)
    items_updated: Mapped[int] = mapped_column(Integer, default=0)
    errors: Mapped[list] = mapped_column(JSONType, default=list)


class RawDocument(Base):
    """Evidencia: respuesta o documento descargado, conservado en disco por hash."""

    __tablename__ = "raw_documents"
    __table_args__ = (UniqueConstraint("url", "sha256"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int | None] = mapped_column(ForeignKey("sources.id", ondelete="SET NULL"))
    url: Mapped[str] = mapped_column(String(2048))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    http_status: Mapped[int | None] = mapped_column(Integer)
    content_type: Mapped[str | None] = mapped_column(String(128))
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    storage_path: Mapped[str] = mapped_column(String(1024))
    text_extracted: Mapped[str | None] = mapped_column(Text)
    pages: Mapped[int | None] = mapped_column(Integer)


class Call(Base):
    """Oportunidad / convocatoria normalizada (estado actual). El histórico vive en CallVersion."""

    __tablename__ = "calls"
    __table_args__ = (
        UniqueConstraint("source_id", "external_id"),
        Index("ix_calls_score", "score"),
        Index("ix_calls_deadline", "deadline"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"))
    external_id: Mapped[str] = mapped_column(String(255))
    title: Mapped[str] = mapped_column(Text)
    source_url: Mapped[str] = mapped_column(String(2048))
    official_url: Mapped[str | None] = mapped_column(String(2048))
    organism: Mapped[str | None] = mapped_column(String(512))
    programme: Mapped[str | None] = mapped_column(String(512))
    country: Mapped[str | None] = mapped_column(String(8))
    funding_type: Mapped[str] = mapped_column(String(32), default="unknown")
    category: Mapped[str] = mapped_column(String(32), default="other")
    status: Mapped[str] = mapped_column(String(16), default="unknown")  # calculado con fechas
    open_date: Mapped[date | None] = mapped_column(Date)
    deadline: Mapped[date | None] = mapped_column(Date)
    total_budget_eur: Mapped[float | None] = mapped_column(Float)
    individual_max_eur: Mapped[float | None] = mapped_column(Float)
    annual_individual_eur: Mapped[float | None] = mapped_column(Float)
    participation: Mapped[str] = mapped_column(String(32), default="unknown")
    admin_complexity: Mapped[str] = mapped_column(String(16), default="unknown")
    keywords: Mapped[list] = mapped_column(JSONType, default=list)
    lead_only: Mapped[bool] = mapped_column(Boolean, default=False)

    record: Mapped[dict] = mapped_column(JSONType)  # CallRecord completo con Facts y evidencias
    content_hash: Mapped[str] = mapped_column(String(64))
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    duplicate_of_id: Mapped[int | None] = mapped_column(ForeignKey("calls.id", ondelete="SET NULL"))
    current_version: Mapped[int] = mapped_column(Integer, default=1)

    eligibility_verdict: Mapped[str | None] = mapped_column(String(16))
    eligibility: Mapped[dict | None] = mapped_column(JSONType)
    score: Mapped[float | None] = mapped_column(Float)
    priority: Mapped[str | None] = mapped_column(String(8))
    score_detail: Mapped[dict | None] = mapped_column(JSONType)
    analysis_status: Mapped[str] = mapped_column(String(16), default="pending")  # pending|done|error

    user_status: Mapped[str] = mapped_column(String(16), default="new")
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    source: Mapped[Source] = relationship(back_populates="calls")
    versions: Mapped[list[CallVersion]] = relationship(
        back_populates="call", order_by="CallVersion.version", cascade="all, delete-orphan"
    )


class CallVersion(Base):
    __tablename__ = "call_versions"
    __table_args__ = (UniqueConstraint("call_id", "version"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    call_id: Mapped[int] = mapped_column(ForeignKey("calls.id", ondelete="CASCADE"))
    version: Mapped[int] = mapped_column(Integer)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    content_hash: Mapped[str] = mapped_column(String(64))
    record: Mapped[dict] = mapped_column(JSONType)
    raw_payload: Mapped[dict | None] = mapped_column(JSONType)
    changes: Mapped[list] = mapped_column(JSONType, default=list)  # [{field, old, new, kind}]

    call: Mapped[Call] = relationship(back_populates="versions")


class Feedback(Base):
    __tablename__ = "feedback"

    id: Mapped[int] = mapped_column(primary_key=True)
    call_id: Mapped[int] = mapped_column(ForeignKey("calls.id", ondelete="CASCADE"), index=True)
    decision: Mapped[str] = mapped_column(String(24))
    reasons: Mapped[list] = mapped_column(JSONType, default=list)
    comment: Mapped[str | None] = mapped_column(Text)
    user: Mapped[str | None] = mapped_column(String(128))
    score_at_decision: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PreferenceWeight(Base):
    """Ajustes aprendidos del feedback: p.ej. keyword:ciberseguridad +3, organism:CDTI -2."""

    __tablename__ = "preference_weights"

    key: Mapped[str] = mapped_column(String(255), primary_key=True)
    delta: Mapped[float] = mapped_column(Float, default=0.0)
    observations: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (UniqueConstraint("dedup_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(24))  # new_high|change|deadline|digest
    call_id: Mapped[int | None] = mapped_column(ForeignKey("calls.id", ondelete="CASCADE"))
    dedup_key: Mapped[str] = mapped_column(String(255))
    channel: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending|sent|error|skipped
    payload: Mapped[dict] = mapped_column(JSONType, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)


class AppSetting(Base):
    """Sobrescrituras de configuración de negocio editables desde la API/UI."""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[dict] = mapped_column(JSONType)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ClientProfile(Base):
    """Perfil de un cliente para saber a qué ayudas puede optar. Se guarda en la base de datos (no en config/),
    para que los datos de clientes no acaben en el repositorio."""

    __tablename__ = "client_profiles"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(255))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    profile: Mapped[dict] = mapped_column(JSONType, default=dict)  # campos de ClientIn (región, tamaño, sectores...)
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    matched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ClientMatch(Base):
    """Resultado de cruzar una convocatoria vigente con el perfil de un cliente."""

    __tablename__ = "client_matches"
    __table_args__ = (UniqueConstraint("client_id", "call_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("client_profiles.id", ondelete="CASCADE"), index=True)
    call_id: Mapped[int] = mapped_column(ForeignKey("calls.id", ondelete="CASCADE"), index=True)
    score: Mapped[float] = mapped_column(Float)
    priority: Mapped[str] = mapped_column(String(8))
    eligibility_verdict: Mapped[str] = mapped_column(String(16))
    eligibility: Mapped[dict] = mapped_column(JSONType)
    recommendation: Mapped[str | None] = mapped_column(Text)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
