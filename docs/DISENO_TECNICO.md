# Funding Radar – Diseño técnico

Versión 1.0 · 30/12/2026 · complementa `ARCHITECTURE.md`, `DATA_MODEL.md`, `SOURCES.md` y `OPERATIONS.md`.

## 1. Pila tecnológica

| Capa | Tecnología |
| --- | --- |
| Lenguaje | Python ≥ 3.11 |
| API | FastAPI + Uvicorn |
| Persistencia | PostgreSQL 16 (JSONB), SQLAlchemy 2, Alembic |
| Contratos de datos | Pydantic 2 (`schemas.py`), salidas JSON validadas |
| HTTP | httpx + tenacity (reintentos), caché en disco |
| Documentos | pdfplumber, pypdf, BeautifulSoup |
| Similitud | rapidfuzz |
| Planificador | APScheduler 3 (cron) |
| Panel | Streamlit + pandas (sólo habla con la API) |
| IA (opcional) | Anthropic u OpenAI-compatible, detrás de `LLMProvider` |
| Despliegue | Docker Compose; imagen publicada en GHCR por GitHub Actions; Portainer |
| Calidad | pytest + respx (HTTP simulado), ruff |

## 2. Componentes y procesos

```
worker (APScheduler) ─► funding-radar crawl ─► proceso hijo por fuente ─► Pipeline.run_source()
                                                   └─► match-clients ─► notificaciones
api (FastAPI) ◄── dashboard (Streamlit)
        └──────────► PostgreSQL ◄── worker
volumen radardata: evidencias (/data/evidence), caché HTTP, notificaciones a fichero, logs de rastreo
```

| Servicio | Imagen / comando | Función |
| --- | --- | --- |
| `db` | postgres:16-alpine (memoria ajustada) | Base de datos, volumen `pgdata` |
| `api` | `ghcr.io/isaacsabando/claude:<sha>` · `api` | Aplica migraciones, sincroniza fuentes (`seed-sources`) y sirve la API (publicada sólo en 127.0.0.1:8000) |
| `worker` | misma imagen · `worker` (`funding-radar scheduler`) | Ejecuta los trabajos programados |
| `dashboard` | misma imagen · `dashboard` | Panel Streamlit (puerto 8501) protegido con contraseña |

**Memoria**: cada fuente se rastrea en un proceso hijo que termina al acabar, de forma que el sistema recupera toda
su memoria (el pico bajó de > 1,7 GB a ~150 MB). Las descargas están limitadas a 30 MB.

## 3. Estructura del código (`src/funding_radar`)

| Paquete | Responsabilidad | Ficheros clave |
| --- | --- | --- |
| `connectors` | Interfaz `Connector.fetch() → RawCall`, `normalize() → CallRecord`; registro | `base.py`, `registry.py`, `bdns.py`, `eu_ft.py`, `cascade_hub.py`, `curated.py` |
| `crawler` | Orquestación por fuente, savepoints, salud de fuentes, sincronización YAML | `runner.py` |
| `http` | `PoliteClient` (ritmo por host, robots.txt, reintentos, caché ETag/TTL) y `EvidenceStore` | `client.py` |
| `analyzer` | Extracción de texto y reglas; IA con verificación de citas | `document_analyzer.py`, `rules.py`, `textutils.py` |
| `llm` | Proveedores de IA con salida estructurada | `base.py`, `anthropic_provider.py`, `openai_provider.py` |
| `eligibility` | Comprobaciones y veredicto | `checker.py` |
| `scoring` | Estado calculado, importe anual individual, componentes y topes | `scorer.py` |
| `dedup` | Huella, similitud, versiones y tipo de cambio | `engine.py` |
| `notify` | Cola idempotente, SMTP, Slack, fichero; plantillas Jinja2 | `engine.py`, `templates/` |
| `feedback` | Pesos de preferencia acotados | `engine.py` |
| `clients` | Perfiles de cliente, tipos de cliente, encaje y evidencia de subcontratación | `matcher.py` |
| `discovery` | Búsqueda web y minería de dominios → fuentes candidatas | `source_discovery.py` |
| `api` | Endpoints REST | `main.py` |
| raíz | Configuración, BD, modelos, esquemas, CLI, planificador | `settings.py`, `db.py`, `models.py`, `schemas.py`, `cli.py`, `scheduler.py` |

## 4. Modelo de datos

Tablas (detalle en `DATA_MODEL.md`): `sources`, `crawl_runs`, `raw_documents`, `calls`, `call_versions`,
`feedback`, `preference_weights`, `notifications`, `app_settings`, `client_profiles`, `client_matches`.

- `calls.record` guarda el `CallRecord` completo (todos los `Fact` con evidencias); las columnas desnormalizadas
  (`status`, `deadline`, `score`, `organism`…) sirven para filtrar y ordenar.
- `client_matches` es único por (`client_id`, `call_id`) y se recalcula entero en cada encaje.
- Migraciones: `0001_initial_schema`, `0002_client_profiles`.

### Contrato `CallRecord` (resumen)
Identidad (`source_key`, `external_id`, `title`, `source_url`), `Fact` para organismo, programa, país, regiones,
modalidad, categoría, fechas, `total_budget_eur`, `individual_max_eur`, `individual_min_eur`, `per_project_max_eur`,
intensidad, duración, participación, beneficiarios, complejidad; además `deadline_text`, `is_rolling`,
`status_reported`, `requirements`, `documents`, `lead_only`.

## 5. Pipeline por fuente (`Pipeline.run_source`)

1. `connector.fetch()` produce `RawCall` (dato bruto, no confiable).
2. Por elemento, dentro de un *savepoint*: `normalize()` → descarga de documentos (`EvidenceStore`, SHA-256) →
   `DocumentAnalyzer` (reglas + IA opcional) → `dedup` (alta, versión o duplicado) → `check_eligibility` →
   `score_call` → cola de notificaciones.
3. Errores por elemento en `crawl_runs.errors` sin detener la fuente; 5 fallos globales seguidos → `error`.

## 6. Conectores

| Conector | Interfaz | Particularidades |
| --- | --- | --- |
| `bdns` | API REST oficial `/bdnstrans/api` (búsqueda + detalle + documentos) | Filtros por órganos, tipo de administración, beneficiario y finalidad. Opciones: `only_open`, `latest_edition_only`, `open_lines_max_age_days`, `text_deadline_keep_days`. Líneas permanentes: concesión directa con `abierto=true`, sin fecha de fin y sin redacción nominativa → `is_rolling` |
| `eu_ft` | API SEDIA del portal F&T (POST) | *Topics* de subvención y *competitive calls*; estado recalculado con fechas |
| `cascade_hub` | WordPress REST | Datos `estimated`, `lead_only` |
| `curated` | YAML local (`curated_calls.yaml`, `curated_challenges.yaml`) | Todo `estimated` con evidencia `manual`; `lead_only` salvo `verified: true` |

Añadir un conector: clase en `connectors/`, entrada en `registry.py`, fuente en `sources.yaml` y tests con
respuestas reales grabadas en `tests/fixtures/`.

## 7. Algoritmos

### Estado
`deadline < hoy` → cerrada; `open_date > hoy` → próxima; con plazo → abierta; `status_reported == open` → abierta;
si no, desconocido.

### Plazos
Fecha estructurada de la fuente; si falta, fecha absoluta escrita en el plazo de texto («31 de diciembre de
2026»). El analizador no acepta plazos en líneas permanentes ni plazos anteriores a la apertura.

### Elegibilidad
Comprobaciones: `open_competition`, `beneficiary_type`, `geography`, `deadline`, `consortium`, `sector`,
`target_company`, `sme_size`, `official_source`. Un fallo obligatorio → no elegible; sin desconocidos → elegible;
con desconocidos → probable o a confirmar.

### Puntuación
`score = Σ(peso_i/Σpesos)·100·raw_i + bonus_categoría + ajuste_feedback`, con los pesos, topes y escalas de
`config/scoring.yaml` (detalle en `ARCHITECTURE.md`).

### Encaje de clientes
`build_profile()` deriva un perfil con la forma de `company_profile.yaml` (región, tamaño, temas, sector; sin
liderar consorcios), evalúa cada convocatoria vigente y guarda las que no son «no elegible» con puntuación ≥ 20. La
subcontratación se marca si la ficha contiene alguno de los términos de `subcontracting_terms`.

## 8. API REST

| Método y ruta | Uso |
| --- | --- |
| `GET /health` | Salud |
| `GET /opportunities` | Lista con filtros (texto, puntuación, importe, modalidad, categoría, país, organismo, complejidad, estado, elegibilidad, fechas, seguimiento, duplicados) |
| `GET /opportunities/{id}` · `POST /opportunities/{id}/feedback` | Ficha y seguimiento |
| `GET/POST /sources` · `PATCH /sources/{key}` | Registro de fuentes y activación |
| `GET /runs` · `GET /stats` · `GET /preferences` | Ejecuciones, estadísticas, pesos aprendidos |
| `GET/PATCH /config/{name}` | Configuración `company` y `scoring` (se guarda en `app_settings`) |
| `GET /clients` · `PUT/DELETE /clients/{key}` · `GET /clients/{key}/matches` · `POST /clients/{key}/rematch` | Clientes concretos |
| `GET /segments` · `POST /segments/sync` | Tipos de cliente |

Autenticación por cabecera `X-API-Key` si `FR_API_TOKEN` está definida. La API sólo se publica en el propio servidor.

## 9. Configuración

| Fichero / variable | Contenido |
| --- | --- |
| `config/sources.yaml` | Fuentes, conectores y parámetros |
| `config/company_profile.yaml` | Perfil de Artisca (región, tamaño, perfil tecnológico, capacidad) |
| `config/scoring.yaml` | Pesos, rangos, escalas, topes |
| `config/client_segments.yaml` | Tipos de cliente y términos de subcontratación |
| `config/curated_calls.yaml`, `config/curated_challenges.yaml` | Fichas curadas |
| `reports/*.md` | Informes que muestra el panel |
| Variables `FR_*` | BD, IA, búsqueda, SMTP, Slack, crons, token de API, contraseña del panel, imagen (`FR_IMAGE`) |

Las credenciales sólo se leen de variables de entorno; el repositorio es público y no contiene datos de clientes.

## 10. Seguridad

- Contenido externo delimitado en los prompts, neutralización de delimitadores, detección de patrones de inyección,
  salida validada con Pydantic y verificación de citas. La IA no puede cambiar puntuaciones ni configuración.
- Contraseña del panel con comparación en tiempo constante; API en `127.0.0.1`; token opcional.
- Ninguna acción hacia terceros salvo lecturas HTTP y notificaciones internas.

## 11. Despliegue y operación

- Cada `push` a `main` ejecuta CI (ruff + pytest) y publica `ghcr.io/isaacsabando/claude:<sha completo>`.
- En Portainer se fija `FR_IMAGE` a ese sha y se actualiza la pila; `api` aplica las migraciones y sincroniza las fuentes al arrancar.
- Rastreo manual: `nohup funding-radar crawl --force > /data/crawl.log 2>&1 &`.
- Procedimientos (estado, memoria, contraseñas, clientes) en `OPERATIONS.md`.

## 12. Pruebas

95 pruebas: conectores con respuestas reales grabadas, reglas de extracción, analizador, elegibilidad y
puntuación, deduplicación, pipeline completo con HTTP simulado, API, clientes y tipos de cliente, líneas
permanentes y fichas curadas. Pruebas contra APIs reales con `FR_LIVE_TESTS=1`.
