# Operación, calidad y seguridad

## Requisitos de calidad y cómo se cumplen

| Requisito | Implementación |
|---|---|
| No inventar convocatorias, importes, fechas ni requisitos | `Fact.unknown` por defecto; reglas con cita; valores IA descartados si la cita no existe literalmente en el documento o no contiene el valor |
| Citar fuente oficial y conservar evidencias | `Evidence` por dato; `raw_documents` + ficheros por SHA-256; `call_versions.raw_payload` guarda la respuesta original |
| Verificado / estimado / desconocido | `FactStatus`; visible en la ficha y en la API |
| Distinguir subvención, préstamo, inversión, premio, contrato | `FundingType` (instrumentos BDNS, `typesOfAction` F&T, texto) |
| Vigencia | estado calculado diariamente por fechas (`rescore`), no el publicado |
| Versiones y ampliaciones de plazo | `call_versions.changes[].kind = deadline_extended` + alerta |
| Reintentos, límites, caché, errores | `PoliteClient` (tenacity, rate limit por host, ETag/TTL), `crawl_runs.errors`, salud de fuente |
| Respetar condiciones de uso | `robots.txt`, User-Agent identificable (`FR_CONTACT_URL`), `terms_reviewed` obligatorio para activar |
| Contenido web/PDF no confiable | delimitación, neutralización de delimitadores, detección de inyección, salida validada |
| Sin envíos automáticos | ningún módulo envía solicitudes; las notificaciones son internas |
| Credenciales en variables de entorno | `pydantic-settings` (`FR_*`), `.env` fuera del control de versiones |

## Monitorización
- `GET /runs`: últimas ejecuciones por fuente con errores.
- `GET /sources`: `consecutive_failures`, `last_error`, `last_success_at`.
- Logs del contenedor `worker` (`docker compose logs -f worker`).

## Copias de seguridad

```bash
docker compose exec db pg_dump -U funding funding_radar > backup.sql
```

Volumen `radardata` (`/data/evidence`): evidencias documentales.

## Añadir una fuente
1. Investigar interfaz oficial y condiciones (documentar en `docs/SOURCES.md`).
2. Implementar `Connector` en `src/funding_radar/connectors/` y registrarlo en `registry.py`.
3. Guardar respuestas reales en `tests/fixtures/` y escribir pruebas de normalización.
4. Añadir la fuente a `config/sources.yaml` (`status: candidate`) y activarla desde el dashboard o la API.
