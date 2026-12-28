# Arquitectura

## Visión general

```
                    ┌──────────────────────── worker (APScheduler) ────────────────────────┐
                    │ crawl · rescore · deadlines · digest · discover                       │
                    └───────────────┬───────────────────────────────────────────────────────┘
                                    │
 config/*.yaml ──► Source Registry ─┤
 (+ app_settings)   (tabla sources) │
                                    ▼
             ┌─────────────── Call Crawler (Pipeline) ────────────────┐
             │ Connector.fetch() ─► RawCall ─► Connector.normalize()  │
             │      │  (BDNS API · SEDIA API · WP REST · RSS · HTML ·  │
             │      │   Playwright en el futuro)                       │
             │      ▼                                                  │
             │ PoliteClient: rate limit/host · reintentos · robots.txt │
             │               caché ETag/TTL · EvidenceStore (SHA-256)  │
             │      ▼                                                  │
             │ Document Analyzer (PDF/DOCX/HTML → reglas + IA opcional)│
             │      ▼                                                  │
             │ Deduplication Engine (huella, similitud, versiones)     │
             │      ▼                                                  │
             │ Eligibility Checker ─► Opportunity Scorer (+ Feedback)  │
             │      ▼                                                  │
             │ Notification Engine (cola idempotente)                  │
             └──────────────────────────┬──────────────────────────────┘
                                        ▼
                              PostgreSQL (JSONB)
                                        ▲
                     FastAPI (/opportunities, /sources, /config…)
                                        ▲
                               Streamlit dashboard
```

Procesos (Docker Compose): `db` (PostgreSQL 16), `api` (FastAPI, aplica migraciones), `worker` (planificador
autónomo), `dashboard` (Streamlit, sólo habla con la API).

## Principios de diseño

1. **Ningún dato sin procedencia.** Todo campo sustantivo de una convocatoria es un `Fact[T]`
   (`value`, `status ∈ {verified, estimated, unknown}`, `evidence[]` con URL, cita literal, página, método, fecha).
   - `verified`: campo estructurado de una API oficial, o cita literal comprobada en un documento oficial.
   - `estimated`: heurística, cálculo, agregador no oficial o regla sobre texto.
   - `unknown`: no disponible. **Nunca se rellena con suposiciones.**
2. **Presupuesto individual ≠ presupuesto total.** Se modelan por separado `total_budget_eur`,
   `per_project_max_eur` (consorcio) e `individual_max_eur`. El scorer trabaja con el **importe individual anual**;
   si solo existe el máximo por proyecto colaborativo, se estima dividiendo por `default_consortium_size`
   (configurable) y por la duración, y se marca como estimado.
3. **El estado se calcula, no se copia.** La API de F&T devuelve convocatorias "open" con plazos vencidos; el estado
   (`open/forthcoming/closed/unknown`) se recalcula con las fechas cada día.
4. **Contenido externo = datos no confiables.** Delimitación explícita en los prompts, neutralización de
   delimitadores falsos, detección de patrones de inyección, salida JSON validada con Pydantic y verificación de citas.
   El LLM no puede cambiar puntuaciones ni configuración: sólo propone valores que el código valida.
5. **Integraciones progresivas.** Cada conector implementa `Connector.fetch()/normalize()` y se registra en
   `connectors/registry.py`. Una fuente sólo se activa con conector implementado **y** condiciones de uso revisadas
   (la API lo impone).
6. **Tolerancia a fallos.** Cada elemento se procesa en un *savepoint*; un error se registra en `crawl_runs.errors`
   sin detener el rastreo. 5 fallos globales consecutivos ponen la fuente en estado `error`.

## Módulos (src/funding_radar)

| Módulo | Ficheros | Responsabilidad |
|---|---|---|
| Source Discovery | `discovery/source_discovery.py` | consultas ES/EN (Brave/SerpAPI) y minería de dominios oficiales → fuentes `candidate` con evidencia y relevancia |
| Source Registry | `models.Source`, `config/sources.yaml`, `crawler/runner.sync_sources_from_yaml` | método, frecuencia, fiabilidad, estado, salud, condiciones de uso |
| Call Crawler | `connectors/*`, `crawler/runner.py`, `http/client.py` | rastreo API/RSS/HTML; Playwright reservado para webs que lo exijan |
| Document Analyzer | `analyzer/document_analyzer.py`, `analyzer/rules.py`, `analyzer/textutils.py`, `llm/*` | extracción estructurada con evidencias |
| Eligibility Checker | `eligibility/checker.py` | checks obligatorios/no obligatorios → `eligible/likely/uncertain/not_eligible` |
| Opportunity Scorer | `scoring/scorer.py` | componentes ponderados, topes, prioridad, confianza, recomendación |
| Deduplication Engine | `dedup/engine.py` | identidad, duplicados, versiones y tipo de cambio |
| Notification Engine | `notify/engine.py`, `notify/templates/` | alertas, plazos, resumen semanal |
| Dashboard | `dashboard/app.py`, `api/main.py` | consulta, filtros, ficha, seguimiento, configuración |
| Feedback Engine | `feedback/engine.py` | decisiones → `preference_weights` acotados |

## Puntuación (0-100)

`score = Σ (peso_i / Σpesos) · 100 · raw_i + bonus_categoría + ajuste_feedback`, con topes:

| Componente (peso por defecto) | raw |
|---|---|
| `budget_fit` (25) | 1.0 en 10–100 k€/año; 0.75 hasta 150 k€; 0.45 hasta 200 k€; 0.1 por encima; 0.5 si desconocido |
| `funding_type` (15) | subvención 1.0, premio 0.9, contrato 0.7, préstamo 0.3, inversión 0.2… |
| `tech_fit` (20) | coincidencias ponderadas con el perfil tecnológico (título ×2); 0 si sector excluido |
| `participation` (10) | individual 1.0, consorcio opcional 0.75, obligatorio 0.3 |
| `admin_complexity` (10) | baja 1.0, media 0.6, alta 0.2 |
| `eligibility` (10) | eligible 1.0, likely 0.8, uncertain 0.5, not_eligible 0 |
| `timing` (10) | 1.0 entre 21 y 120 días; penaliza < días mínimos de preparación |

Topes: > 200 k€/año → máx. 40 (baja prioridad); no elegible → 15; cerrada → 10; encaje tecnológico bajo → 55;
confianza de datos < 0.45 → prioridad máxima "media". Feedback: ±10 puntos como máximo.

## Proveedores de IA

`llm/base.py` define `LLMProvider.complete_structured(system, user, schema) -> BaseModel`. Implementaciones:
`AnthropicProvider` (SDK oficial, `messages.parse` con `output_format` Pydantic y *fallback* de servidor),
`OpenAIProvider` (JSON mode + validación Pydantic; compatible con Azure/servidores locales) y `NullProvider`.
Añadir un proveedor = una clase + una rama en `get_provider()`.
