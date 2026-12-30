# Funding Radar – Lista de tareas para el sistema completo

Versión 1.0 · 30/12/2026. Prioridad: **P1** imprescindible · **P2** importante · **P3** mejora.
Esfuerzo orientativo en jornadas (j) de una persona. Cada tarea indica el requisito que cubre (`REQUISITOS.md`).

## 0. Hecho

Arquitectura y contratos con procedencia · conectores BDNS (Estado, CDTI, Cantabria, Asturias, ayudas abiertas), EU
F&T, Cascade Hub y fichas curadas · analizador de documentos · elegibilidad · puntuación · deduplicación y
versiones · notificaciones · feedback · clientes y tipos de cliente · panel con ayudas abiertas, informes y retos
privados · planificador · Docker/GHCR/Portainer · 95 pruebas.

## 1. Puesta en marcha y validación (P1)

| # | Tarea | Req. | Esf. | Criterio de hecho |
| --- | --- | --- | --- | --- |
| 1.1 | Desplegar la última imagen y completar un rastreo completo, incluida «ayudas estatales abiertas» | RNF-01 | 0,5 j | Todas las fuentes `ok` en Ejecuciones |
| 1.2 | Configurar SMTP o Slack para las alertas | RF-31 | 0,5 j | Llega el resumen semanal |
| 1.3 | Cambiar las contraseñas expuestas (panel y PostgreSQL) | RNF-07 | 0,5 j | Contraseñas nuevas en Portainer |
| 1.4 | Revisar 30 oportunidades y medir importes y prioridad | §4 | 2 j | Informe de calidad; errores convertidos en tests |
| 1.5 | Verificar en web oficial las fichas curadas (Mi Primer Proyecto, Cervera, Eurostars, retos) | RF-10 | 1 j | `verified: true` o datos corregidos |
| 1.6 | Copia de seguridad diaria de PostgreSQL y del volumen de evidencias | RNF-09 | 1 j | Restauración probada |

## 2. Fuentes nacionales (P1–P2)

| # | Tarea | Req. | Esf. | Criterio de hecho |
| --- | --- | --- | --- | --- |
| 2.1 | Conector BOE (sumario diario): convocatorias y ampliaciones de plazo | RF-07 | 3 j | Detecta en el día una ampliación ya conocida |
| 2.2 | Plazos relativos → fecha estimada con la fecha del extracto | RF-17 | 2 j | Puertos 4.0 con cierre estimado y marcado `estimado` |
| 2.3 | Conector PLACE (ATOM) con filtro CPV TIC y consultas preliminares de mercado | RF-08 | 3 j | Licitaciones TIC relevantes con evidencia |
| 2.4 | Conector TED API v3 | RF-08 | 2 j | Igual que 2.3 en ámbito UE |
| 2.5 | Fuentes autonómicas adicionales si hay clientes fuera de Cantabria y Asturias | RF-05 | 1 j/CA | Nueva fuente `bdns_<ca>` validada |

## 3. Webs sin API (P2)

| # | Tarea | Req. | Esf. | Criterio de hecho |
| --- | --- | --- | --- | --- |
| 3.1 | Conector HTML genérico configurable (selectores en `sources.config`) | RF-09 | 4 j | ENISA, AEI y NLnet activos |
| 3.2 | Detección de cambios por hash de página para webs de programas | RF-09, RF-11 | 2 j | Aviso cuando cambia una página vigilada |
| 3.3 | Vigilar las webs de retos privados (Xtela, ANCES, I'MNOVATION, ONCE Innova, Sacyr, Energy Starter, PERSEO, BAT) | RF-11 | 3 j | Aviso al publicarse la edición 2027 |
| 3.4 | Conector Playwright para webs con renderizado en cliente (p. ej. portal de ayudas de SODERCAN), si sus condiciones lo permiten | RF-09 | 3 j | Fuente validada o descartada con motivo |
| 3.5 | Conectores de agendas de retos (El Referente, madri+d) como pistas | RF-11 | 2 j | Retos nuevos como `pendiente de verificar` |

## 4. Inteligencia (P2–P3)

| # | Tarea | Req. | Esf. | Criterio de hecho |
| --- | --- | --- | --- | --- |
| 4.1 | Activar IA para extracción de bases con verificación de citas y medir mejora frente a reglas | RF-15 | 2 j | Más campos `verificado` sin errores nuevos |
| 4.2 | Previsión automática de la próxima edición de convocatorias recurrentes | RF-24 | 4 j | El informe de recurrencia se genera solo |
| 4.3 | Aprendizaje del feedback con un modelo explicable (regresión logística) | RF-22 | 3 j | Mejora medida de la precisión de prioridad alta |
| 4.4 | Búsqueda de socios para consorcios (F&T *partner search*) | — | 3 j | Socios sugeridos por convocatoria |
| 4.5 | Mejorar la detección de subcontratación leyendo las bases | RF-23 | 2 j | «Consta» con cita de las bases |
| 4.6 | Activar el descubrimiento de fuentes con clave de búsqueda | RF-03 | 0,5 j | Candidatas nuevas semanales |

## 5. Panel y uso (P2)

| # | Tarea | Req. | Esf. | Criterio de hecho |
| --- | --- | --- | --- | --- |
| 5.1 | Marcar fichas curadas como verificadas desde el panel | RF-29 | 1 j | Cambio guardado con fecha y persona |
| 5.2 | Editar tipos de cliente desde el panel | RF-30 | 2 j | Sin tocar el YAML |
| 5.3 | Calendario de plazos y ventanas previstas, exportable a iCal | RF-32 | 3 j | Calendario con abiertas, próximas y estimadas |
| 5.4 | Ficha de cliente con CSV y PDF para visitas comerciales | RF-23 | 2 j | Documento descargable |
| 5.5 | Informes generados desde la base de datos en lugar de Markdown fijo | RF-27 | 3 j | Informes al día tras cada rastreo |

## 6. Operación y seguridad (P2–P3)

| # | Tarea | Req. | Esf. | Criterio de hecho |
| --- | --- | --- | --- | --- |
| 6.1 | Alertas de salud de fuentes (errores seguidos, 0 elementos inesperados) | RNF-10 | 1 j | Aviso por el canal configurado |
| 6.2 | Métricas Prometheus y panel de operación | RNF-10 | 2 j | Duración, memoria y errores por fuente |
| 6.3 | Inicio de sesión individual (SSO) y registro de cambios por usuario | RNF-08 | 3 j | Acceso por usuario y auditoría |
| 6.4 | Política de retención de evidencias y caché | RNF-09 | 1 j | Espacio en disco acotado |
| 6.5 | Pruebas del panel (Playwright) en CI | RNF-12 | 2 j | Las pestañas cargan sin errores en CI |
| 6.6 | Actualizar dependencias y la advertencia de `httpx` en el cliente de pruebas | RNF-12 | 0,5 j | CI sin avisos |

## Orden recomendado

1. Bloque 1 completo (validar con uso real antes de añadir más fuentes).
2. 2.2 y 2.1 (plazos y BOE), luego 3.3 (retos privados), que es lo que más oportunidades añade.
3. 5.1, 5.3 y 6.1.
4. Resto según el feedback de uso.

Total orientativo pendiente: unas 65 jornadas (suma de las tareas).
