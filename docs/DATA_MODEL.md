# Modelo de datos

PostgreSQL 16; columnas JSON como `JSONB`. Migraciones en `migrations/versions` (Alembic).

```
sources 1─* crawl_runs
sources 1─* calls 1─* call_versions
sources 1─* raw_documents            (evidencias: ficheros en /data/evidence/<sha[:2]>/<sha>)
calls   1─* feedback
calls   1─* notifications
calls   *─1 calls (duplicate_of_id)
preference_weights, app_settings     (aprendizaje y configuración editable)
```

## Tablas

### `sources` — Source Registry
`key` (único), `name`, `base_url`, `method` (api|rss|html|playwright|wp_rest|manual), `connector`,
`reliability` (official|official_aggregator|third_party), `jurisdiction`, `tier`, `status`
(active|candidate|paused|rejected|error), `check_every_hours`, `min_interval_s`, `terms_url`, `terms_reviewed`,
`config` (JSONB, parámetros del conector), `discovered_by`, `discovery_evidence`, `relevance_score`,
`last_checked_at`, `last_success_at`, `consecutive_failures`, `last_error`.

### `crawl_runs`
Una fila por ejecución de fuente: `status` (running|ok|partial|error), `items_seen/new/updated`, `errors` (JSONB).

### `raw_documents` — evidencias
`url`, `sha256`, `storage_path`, `content_type`, `http_status`, `size_bytes`, `text_extracted`, `pages`.
Único por (`url`, `sha256`): una nueva versión del PDF genera una nueva fila.

### `calls` — oportunidades (estado actual)
- Identidad: (`source_id`, `external_id`) único; `fingerprint` (título normalizado + organismo); `duplicate_of_id`.
- Columnas desnormalizadas para filtrar/ordenar: `title`, `official_url`, `organism`, `programme`, `country`,
  `funding_type`, `category`, `status` (calculado), `open_date`, `deadline`, `total_budget_eur`,
  `individual_max_eur`, `annual_individual_eur`, `participation`, `admin_complexity`, `keywords`, `lead_only`.
- `record` (JSONB): `CallRecord` completo con todos los `Fact` y evidencias.
- Evaluación: `eligibility_verdict`, `eligibility` (checks), `score`, `priority`, `score_detail`
  (componentes, topes, confianza, recomendación, avisos).
- Seguimiento: `user_status` (new|interested|applying|submitted|won|lost|discarded), `first_seen_at`,
  `last_seen_at`, `last_changed_at`, `current_version`, `content_hash`.

### `call_versions`
Instantánea por cambio sustantivo: `version`, `content_hash`, `record`, `raw_payload` (respuesta original de la
fuente), `changes` = `[{field, old, new, kind}]` con `kind` ∈ `deadline_extended`, `deadline_shortened`,
`deadline_published`, `budget_changed`, `documents_changed`, `status_changed`, `modified`.

### `feedback`
`decision`, `reasons[]`, `comment`, `user`, `score_at_decision`, `created_at`.

### `preference_weights`
`key` (`organism:…`, `category:…`, `funding_type:…`, `source:…`, `keyword:…`), `delta` (±5 por clave),
`observations`.

### `notifications`
Cola idempotente: `dedup_key` único (`new_high:<id>`, `change:<id>:v<n>`, `deadline:<id>:<días>`,
`digest:<fecha>`), `kind`, `channel`, `status`, `payload`, `error`.

### `app_settings`
Sobrescrituras de `company` y `scoring` hechas desde la API/UI (se fusionan con el YAML).

## Contrato `CallRecord` (Pydantic, `schemas.py`)

```jsonc
{
  "source_key": "eu_ft_cascade", "external_id": "47108154", "title": "...", "source_url": "...",
  "deadline": {"value": "2027-07-13", "status": "verified",
               "evidence": [{"source_url": "https://ec.europa.eu/...", "quote": "deadlineDate=[...]",
                             "page": null, "method": "api", "captured_at": "..."}], "note": null},
  "individual_max_eur": {"value": 30000, "status": "estimated", "evidence": [...], "note": "regla: «per sme»"},
  "per_project_max_eur": {...}, "total_budget_eur": {...}, "funding_rate_pct": {...},
  "funding_type": {"value": "grant", ...}, "category": {"value": "cascade_fstp", ...},
  "participation": {...}, "admin_complexity": {...}, "beneficiary_types": {...}, "regions": {...},
  "eligible_countries": {...}, "justification_notes": {...},
  "deadline_text": null, "status_reported": "open", "lead_only": false,
  "requirements": ["..."], "keywords": ["..."], "documents": [{"id": 1, "url": "...", "document_id": 3}]
}
```

Modalidades (`FundingType`): `grant`, `loan`, `equity`, `prize`, `contract`, `guarantee`, `tax_incentive`,
`in_kind`, `mixed`, `unknown`. Categorías: `public_grant`, `rdi_call`, `cascade_fstp`, `prize_competition`,
`accelerator`, `tech_challenge`, `innovative_procurement`, `paid_pilot`, `tender`, `loan_programme`, `other`.
