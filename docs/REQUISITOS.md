# Funding Radar – Especificación de requisitos

Versión 1.0 · 30/12/2026. Estado de cada requisito en `main` (commit 8553950):
**✅ Implementado** · **🟡 Parcial** · **⬜ Pendiente**. Las tareas para cerrar los pendientes están en `TAREAS.md`.

(Las dependencias de software no son un requisito funcional: están en `pyproject.toml`.)

## 1. Requisitos funcionales

### Fuentes
| ID | Requisito | Estado |
| --- | --- | --- |
| RF-01 | Mantener un registro de fuentes con método, frecuencia, fiabilidad, estado y salud | ✅ |
| RF-02 | Sólo rastrear fuentes activas con conector implementado y condiciones de uso revisadas | ✅ |
| RF-03 | Descubrir fuentes nuevas y registrarlas como candidatas con evidencia | 🟡 Requiere clave de Brave/SerpAPI, no configurada |
| RF-04 | Registrar en cada fuente si se puede acceder y por qué no | ✅ |
| RF-05 | Rastrear BDNS (Estado, CDTI, Cantabria, Asturias) | ✅ |
| RF-06 | Rastrear el portal EU Funding & Tenders (topics y competitive calls) | ✅ |
| RF-07 | Rastrear el BOE para detectar convocatorias y ampliaciones antes que la BDNS | ⬜ |
| RF-08 | Rastrear compra pública innovadora (PLACE, TED) | ⬜ |
| RF-09 | Rastrear webs de organismos sin API (ENISA, AEI, NLnet, EIT, ESA…) con un conector HTML configurable | ⬜ |
| RF-10 | Mantener fichas curadas de líneas sin ficha propia en BDNS (CDTI) y de retos privados | ✅ |
| RF-11 | Vigilar automáticamente los programas de retos privados y avisar cuando publiquen la edición nueva | ⬜ |

### Datos y análisis
| ID | Requisito | Estado |
| --- | --- | --- |
| RF-12 | Cada dato con valor, estado (verificado/estimado/desconocido) y evidencia | ✅ |
| RF-13 | Conservar el documento original de cada evidencia (SHA-256) | ✅ |
| RF-14 | Separar presupuesto total, máximo por proyecto e importe individual | ✅ |
| RF-15 | Extraer de las bases importe, intensidad, duración, plazo, participación y complejidad | ✅ Reglas; IA opcional |
| RF-16 | Calcular el estado con fechas y tratar las líneas permanentes como abiertas | ✅ |
| RF-17 | Convertir plazos relativos («un mes desde la publicación») en fecha estimada | ⬜ |
| RF-18 | Detectar duplicados entre fuentes y versionar los cambios | ✅ |

### Evaluación
| ID | Requisito | Estado |
| --- | --- | --- |
| RF-19 | Evaluar la elegibilidad con detalle por comprobación | ✅ |
| RF-20 | Puntuar 0–100 con componentes explicados, topes y recomendación | ✅ |
| RF-21 | Rango presupuestario configurable (10–100 k€ preferente, 150 k€ excepcional, > 200 k€ baja prioridad) | ✅ |
| RF-22 | Ajustar la prioridad con el feedback del equipo, de forma acotada y explicable | ✅ |
| RF-23 | Evaluar ayudas para tipos de cliente y clientes concretos, marcando la subcontratación | ✅ |
| RF-24 | Prever la próxima edición de convocatorias recurrentes | 🟡 Informe manual; sin cálculo automático |

### Usuario
| ID | Requisito | Estado |
| --- | --- | --- |
| RF-25 | Panel con lista filtrable, ficha con evidencias y seguimiento | ✅ |
| RF-26 | Lista en vivo de ayudas abiertas con filtro CDTI y exportación CSV | ✅ |
| RF-27 | Publicar informes en el panel | ✅ |
| RF-28 | Editar la configuración de puntuación desde el panel | ✅ |
| RF-29 | Marcar como verificada una ficha curada desde el panel | ⬜ |
| RF-30 | Editar tipos de cliente desde el panel | ⬜ Hoy en YAML |
| RF-31 | Alertas de nuevas oportunidades prioritarias, cambios y plazos; resumen semanal | 🟡 Implementado; SMTP/Slack sin configurar (va a fichero) |
| RF-32 | Calendario de plazos y ventanas previstas | ⬜ |
| RF-33 | No enviar nunca solicitudes ni documentación a terceros | ✅ |

## 2. Requisitos no funcionales

| ID | Requisito | Estado |
| --- | --- | --- |
| RNF-01 | Funcionamiento autónomo programado (rastreo 2 veces al día, recálculo diario, resumen semanal) | ✅ |
| RNF-02 | Memoria acotada: < 300 MB de pico por rastreo | ✅ ~150 MB |
| RNF-03 | Tolerancia a fallos: un error en un elemento no detiene la fuente | ✅ |
| RNF-04 | Ritmo bajo por host, reintentos con espera, `robots.txt`, User-Agent identificable, caché | ✅ |
| RNF-05 | Contenido externo tratado como no confiable; salidas IA validadas y con cita comprobada | ✅ |
| RNF-06 | Credenciales sólo en variables de entorno; sin datos de clientes en el repositorio | ✅ |
| RNF-07 | Acceso al panel con contraseña; API sólo local con token opcional | ✅ |
| RNF-08 | Inicio de sesión individual (SSO) y registro de quién cambia qué | ⬜ |
| RNF-09 | Copias de seguridad de PostgreSQL y de las evidencias | ⬜ |
| RNF-10 | Métricas y alertas de salud de fuentes | 🟡 Salud en BD y panel; sin alertas |
| RNF-11 | Despliegue reproducible con imagen versionada por commit | ✅ |
| RNF-12 | Pruebas automáticas en cada cambio (lint + tests) | ✅ |
| RNF-13 | Integraciones progresivas, validando cada fuente antes de activar la siguiente | ✅ |

## 3. Restricciones

- Python, FastAPI, PostgreSQL, SQLAlchemy, Docker y Streamlit.
- Salidas estructuradas JSON validadas con Pydantic.
- No usar fuentes con acceso autenticado ni contra sus condiciones de uso (p. ej. PYDE).
- Repositorio público: ningún dato de clientes ni credenciales.

## 4. Criterios de aceptación de la fase actual

Medidos durante 2–4 semanas de uso real:

- Precisión de «prioridad alta» ≥ 70 % según el feedback.
- 0 importes individuales `verificado` incorrectos en una muestra de 30 oportunidades.
- Todas las convocatorias relevantes conocidas por otras vías aparecen en el sistema.
- Fuentes sin errores 5 días seguidos.
