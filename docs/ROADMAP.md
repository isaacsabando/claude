# Plan de desarrollo

> La lista de tareas detallada y actualizada (30/12/2026) está en [TAREAS.md](TAREAS.md).

## Fase 0 — Diseño ✅
Arquitectura, modelo de datos, contratos Pydantic con procedencia (`Fact`), investigación de interfaces oficiales.

## Fase 1 — MVP ✅ (este repositorio)
- Conectores BDNS, EU F&T (topics + competitive calls) y Cascade Funding Hub.
- Document Analyzer (reglas + IA opcional verificada), elegibilidad, scoring, deduplicación/versionado,
  notificaciones, feedback, descubrimiento de fuentes, API, dashboard, planificador, Docker, migraciones, pruebas.

**Criterios de calidad para cerrar la fase 1** (medir durante 2-4 semanas de uso real):
- Precisión de "prioridad alta" ≥ 70 % según el feedback del equipo (`feedback` con `interested/applying`).
- 0 importes individuales `verified` incorrectos en una muestra revisada de 30 oportunidades.
- Recall: todas las convocatorias relevantes que el equipo conozca por otras vías aparecen (registrar las que falten).
- Fuentes sin errores 5 días seguidos.

Hallazgos de calidad ya corregidos en esta fase (con test de regresión):
presupuesto total tomado como importe por empresa (SECURE), "cuantía máxima de la convocatoria" como individual,
sublímites de gastos de viaje, "at least three closed financial years" interpretado como consorcio, prácticas y
becas para estudiantes puntuando alto, encaje tecnológico saturado por palabras genéricas.

## Fase 2 — Fuentes nacionales estructuradas
1. BOE (API datos abiertos) para detectar convocatorias y modificaciones (ampliaciones de plazo) antes que BDNS.
2. PLACE (ATOM) + filtro CPV para compra pública innovadora y consultas preliminares de mercado.
3. TED API v3.
4. Ajuste de plazos relativos (`deadline_text` + fecha de publicación del extracto en el boletín → fecha estimada).

## Fase 3 — Webs de organismos y programas
CDTI, Red.es, INCIBE, ENISA, NLnet/NGI, EIT, ESA. Conector HTML genérico configurable (selectores en
`sources.config`) y conector Playwright para webs con renderizado en cliente. Detección de cambios por hash de página.

## Fase 4 — Inteligencia
- IA para clasificación temática fina y resumen de bases (con verificación de citas ya implementada).
- Aprendizaje a partir del feedback acumulado (regresión logística sobre características) sustituyendo los deltas.
- Detección de convocatorias recurrentes y previsión de la próxima edición.
- Búsqueda de socios para consorcios (F&T *partner search*).

## Fase 5 — Operación
Autenticación SSO para el dashboard, métricas Prometheus, alertas de salud de fuentes, copias de seguridad de
PostgreSQL y del volumen de evidencias, retención de evidencias.
