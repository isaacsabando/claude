from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from funding_radar.http.client import PoliteClient
from funding_radar.schemas import CallRecord, RawCall


@dataclass
class SourceSpec:
    """Vista mínima de una fuente para los conectores (desacoplada del ORM)."""

    key: str
    base_url: str
    reliability: str = "official"
    min_interval_s: float | None = None
    config: dict[str, Any] = field(default_factory=dict)


class Connector(ABC):
    name: str = "base"

    def __init__(self, source: SourceSpec, client: PoliteClient):
        self.source = source
        self.client = client
        self.errors: list[str] = []

    @abstractmethod
    def fetch(self) -> Iterator[RawCall]:
        """Obtiene registros en bruto de la fuente. Los errores parciales se acumulan en self.errors."""

    @abstractmethod
    def normalize(self, raw: RawCall) -> CallRecord:
        """Convierte un registro en bruto en un CallRecord con procedencia de cada dato."""

    def get(self, url: str, **kw: Any):
        return self.client.fetch(url, min_interval_s=self.source.min_interval_s, **kw)
