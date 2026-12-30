# Funding Radar

Sistema de vigilancia que **descubre, monitoriza, analiza y prioriza oportunidades de financiación** (subvenciones,
I+D+i, cascade funding/FSTP, premios, aceleradoras, retos, compra pública innovadora y pilotos) para una pyme
tecnológica española de unos 15 empleados.

> Funding Radar **solo informa**: nunca envía solicitudes ni documentación. Cada dato muestra su procedencia
> (URL oficial + cita literal) y su estado: **verificado**, **estimado** o **desconocido**.

## Estado del MVP

| Módulo | Estado |
|---|---|
| Source Registry (`config/sources.yaml` + tabla `sources`) | ✅ 29 fuentes registradas; 4 activas (tier 1) |
| Call Crawler – BDNS (API oficial) | ✅ búsqueda filtrada + detalle + descarga de bases (PDF/DOCX) |
| Call Crawler – EU Funding & Tenders (SEDIA Search API) | ✅ topics de subvención y *competitive calls* (cascade/FSTP) |
| Call Crawler – Cascade Funding Hub (WordPress REST) | ✅ como **pista** no oficial (`lead_only`), enlazada a la oficial |
| Document Analyzer | ✅ reglas deterministas + IA opcional con verificación de citas |
| Eligibility Checker | ✅ tipo de beneficiario, territorio, plazo, público objetivo, consorcio… |
| Opportunity Scorer | ✅ 0-100 configurable, sobre importe **individual anual** |
| Deduplication Engine | ✅ huella + similitud difusa, versiones y ampliaciones de plazo |
| Notification Engine | ✅ alertas, plazos y resumen semanal (email / Slack / fichero) |
| Dashboard (Streamlit) + API (FastAPI) | ✅ filtros, ficha con evidencias, decisiones, fuentes, configuración |
| Feedback Engine | ✅ decisiones → ajustes acotados y explicables de prioridad |
| Source Discovery | ✅ minería de enlaces oficiales + búsqueda web (Brave/SerpAPI, opcional) |

Resto de fuentes (CDTI, Red.es, BOE, TED, PLACE, IGAPE, GAIN, NLnet…) registradas como **candidatas**: se activan
de forma progresiva tras validar calidad (ver [docs/ROADMAP.md](docs/ROADMAP.md) y [docs/SOURCES.md](docs/SOURCES.md)).

## Instalación con Docker (recomendado)

Requisitos: Docker y Docker Compose v2.

```bash
cp .env.example .env
```

Edite `.env` (como mínimo `POSTGRES_PASSWORD`; opcionalmente SMTP/Slack, proveedor de IA y `FR_CONTACT_URL`) y
revise **`config/company_profile.yaml`** (región, tamaño, tecnologías: la región Galicia es un supuesto inicial).

```bash
docker compose up -d --build
```

- Dashboard: http://localhost:8501
- API + documentación OpenAPI: http://localhost:8000/docs

Primer rastreo inmediato (sin esperar al planificador):

```bash
docker compose exec worker funding-radar crawl --force
```

El contenedor **`worker`** ejecuta el planificador de forma autónoma (no depende de Claude Code, Codex ni de ninguna
sesión abierta). Programación por defecto (zona `Europe/Madrid`, configurable en `.env`):

| Tarea | Cuándo | Qué hace |
|---|---|---|
| `crawl` | 06:00 y 14:00 | rastrea fuentes activas cuya frecuencia ha vencido; envía alertas |
| `rescore` | 05:15 diario | recalcula estado/elegibilidad/puntuación (los plazos avanzan) |
| `deadlines` | 07:30 diario | alertas a 14/7/3 días del cierre (seguimiento o prioridad alta) |
| `digest` | lunes 08:00 | resumen semanal |
| `discover` | domingo 04:00 | descubrimiento de fuentes candidatas |

Alternativa sin contenedor permanente: programar `funding-radar crawl` en cron/systemd/Kubernetes CronJob.

## Instalación local (desarrollo)

```bash
python -m venv .venv && . .venv/bin/activate
```

```bash
pip install -e ".[dashboard,llm,dev]"
```

```bash
export FR_DATABASE_URL=postgresql+psycopg://funding:funding@localhost:5432/funding_radar
```

```bash
alembic upgrade head && funding-radar seed-sources
```

```bash
funding-radar crawl --source bdns --limit 20
```

```bash
uvicorn funding_radar.api.main:app --reload
```

```bash
FR_API_BASE_URL=http://localhost:8000 streamlit run dashboard/app.py
```

## CLI

| Comando | Descripción |
|---|---|
| `funding-radar seed-sources` | registra fuentes de `config/sources.yaml` (no pisa cambios hechos en la UI) |
| `funding-radar crawl [--source KEY] [--limit N] [--force] [--no-notify]` | rastreo |
| `funding-radar rescore` | recalcula elegibilidad y puntuaciones |
| `funding-radar deadlines` / `digest` | alertas de plazo / resumen semanal |
| `funding-radar discover` | descubre fuentes candidatas |
| `funding-radar scheduler` | planificador de larga duración |

## Configuración de negocio

Todo es configurable sin tocar código, en YAML o vía API (`PATCH /config/{company|scoring}`, también desde la pestaña
*Configuración* del dashboard; los cambios recalculan las puntuaciones):

- `config/company_profile.yaml`: país/región NUTS, empleados, capacidad (días mínimos de preparación, consorcios),
  tecnologías (pesos) y exclusiones.
- `config/scoring.yaml`: rangos de presupuesto individual anual (10–100 k€ preferente, hasta 150 k€ excepcional,
  >200 k€ baja prioridad con tope 40), pesos, puntuación por modalidad/participación/complejidad, umbrales y límites
  del aprendizaje por feedback.
- `config/sources.yaml`: fuentes, frecuencia, intervalo mínimo entre peticiones y parámetros del conector.

## IA (opcional)

`FR_LLM_PROVIDER=anthropic` (modelo por defecto `claude-opus-5-5`; clave en `ANTHROPIC_API_KEY`) u `openai`
(cualquier API compatible vía `FR_OPENAI_BASE_URL`). Sin proveedor, el sistema funciona con reglas deterministas.
Con Anthropic se activa el *fallback* del servidor ante rechazos del modelo (`fallbacks="default"`).
Las salidas se validan con Pydantic y **cada valor debe venir con una cita literal que se comprueba contra el
documento**; si no, se descarta. El contenido de webs/PDF va delimitado como datos no confiables y se detectan
intentos de inyección de instrucciones.

## Pruebas

```bash
pytest
```

```bash
FR_LIVE_TESTS=1 pytest -m live
```

Las pruebas usan respuestas **reales** capturadas de BDNS, Funding & Tenders y Cascade Funding Hub
(`tests/fixtures`), incluido un PDF de bases real.

## Documentación

- [Diseño funcional](docs/DISENO_FUNCIONAL.md)
- [Diseño técnico](docs/DISENO_TECNICO.md)
- [Requisitos](docs/REQUISITOS.md)
- [Lista de tareas](docs/TAREAS.md)
- [Arquitectura](docs/ARCHITECTURE.md)
- [Modelo de datos](docs/DATA_MODEL.md)
- [Fuentes e interfaces oficiales investigadas](docs/SOURCES.md)
- [Plan de desarrollo / roadmap](docs/ROADMAP.md)
- [Operación, calidad y seguridad](docs/OPERATIONS.md)
