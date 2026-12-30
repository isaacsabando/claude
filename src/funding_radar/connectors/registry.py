"""Registro de conectores implementados. Añadir aquí cada nueva integración tras validarla."""
from __future__ import annotations

from funding_radar.connectors.base import Connector, SourceSpec
from funding_radar.connectors.bdns import BDNSConnector
from funding_radar.connectors.cascade_hub import CascadeHubConnector
from funding_radar.connectors.curated import CuratedConnector
from funding_radar.connectors.eu_ft import EUFundingTendersConnector
from funding_radar.http.client import PoliteClient

CONNECTORS: dict[str, type[Connector]] = {
    "bdns": BDNSConnector,
    "eu_ft": EUFundingTendersConnector,
    "cascade_hub": CascadeHubConnector,
    "curated": CuratedConnector,
}


def build_connector(connector_name: str, spec: SourceSpec, client: PoliteClient) -> Connector:
    try:
        cls = CONNECTORS[connector_name]
    except KeyError as e:
        raise ValueError(f"Conector no implementado: {connector_name}") from e
    return cls(spec, client)
