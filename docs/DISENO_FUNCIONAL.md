# Funding Radar – Diseño funcional

Versión 1.0 · 30/12/2026 · describe la aplicación tal como está implementada en `main` (commit 8553950).

## 1. Objetivo

Funding Radar vigila de forma autónoma las fuentes públicas y privadas de financiación y devuelve, priorizadas,
las oportunidades que encajan con Artisca (pyme tecnológica de unos 15 empleados con sede en Cantabria) y con sus
clientes. Sustituye la búsqueda manual en boletines, portales y webs de empresas por una lista única, con
evidencias y explicación de cada puntuación.

**El sistema sólo informa.** Nunca presenta solicitudes ni envía documentación a terceros.

## 2. Usuarios

| Perfil | Qué hace |
| --- | --- |
| Dirección / responsable de financiación | Revisa la lista priorizada, decide a qué presentarse y marca el seguimiento |
| Equipo comercial | Busca ayudas que pueden pedir los clientes subcontratando a Artisca |
| Administrador técnico | Despliega, configura fuentes y credenciales, revisa ejecuciones |

Hay un único rol con contraseña de acceso al panel (`FR_DASHBOARD_PASSWORD`) y, opcionalmente, una clave para la API.

## 3. Conceptos

- **Oportunidad (convocatoria)**: ayuda, préstamo, premio, reto, piloto pagado, licitación o *open call*.
- **Fuente**: sitio o API de donde se obtienen oportunidades. Estados: `active`, `candidate`, `paused`,
  `rejected`, `error`. Sólo se rastrean las activas con conector implementado y condiciones de uso revisadas.
- **Dato con procedencia (`Fact`)**: cada dato relevante lleva valor, estado (`verificado`, `estimado`,
  `desconocido`) y evidencia (URL, cita literal, página, método, fecha). Nada se rellena sin evidencia.
- **Importe individual anual**: lo que puede recibir *una* empresa al año. Es distinto del presupuesto total de la
  convocatoria y del máximo por proyecto en consorcio.
- **Estado calculado**: `abierta`, `próxima`, `cerrada`, `desconocido`, calculado cada día con las fechas (el que
  publica la fuente no es fiable). Las líneas permanentes (p. ej. CDTI) son «abierta todo el año».
- **Ficha curada / pista**: oportunidad mantenida a mano o procedente de un agregador no oficial; se marca
  «pendiente de verificar».
- **Tipo de cliente (segmento)**: perfil genérico de cliente de Artisca (industria de Cantabria, comercio de
  Asturias…) que se evalúa contra las ayudas vigentes.

## 4. Funcionalidades

### F1. Descubrimiento y registro de fuentes
- Catálogo de fuentes en `config/sources.yaml`, sincronizado con la base de datos en cada arranque.
- Descubrimiento de fuentes nuevas por búsqueda web (requiere clave de Brave o SerpAPI) y por los dominios que
  aparecen en las convocatorias ya capturadas. Lo descubierto queda como `candidate` hasta que una persona lo revisa.
- Cada fuente guarda su salud: última ejecución correcta, fallos consecutivos, último error y la nota de acceso.

### F2. Rastreo de convocatorias
Fuentes activas a 30/12/2026:

| Fuente | Qué recoge |
| --- | --- |
| BDNS nacional | Convocatorias del Estado para pymes (I+D+i, industria, comercio), últimos 21 días |
| BDNS CDTI | Todas las líneas del CDTI abiertas; sólo la edición más reciente de cada línea |
| BDNS ayudas estatales abiertas | Convocatorias del Estado de los últimos 14 meses que siguen abiertas |
| BDNS Cantabria / Asturias | Consejerías, SODERCAN, ICAF, SEKUENS, SRP, Cámaras… |
| EU Funding & Tenders | *Topics* de Horizonte Europa, Digital Europe, EIC… y *competitive calls* (cascada) |
| Cascade Funding Hub | Pistas de *open calls* en cascada (agregador privado) |
| Fichas curadas | Mi Primer Proyecto CDTI, Transferencia Cervera, Eurostars |
| Retos de empresas privadas | Xtela, ANCES, ACCIONA, Sacyr, Repsol, ONCE, BAT, EDP, Iberdrola |

Se ejecuta solo dos veces al día (06:00 y 14:00, hora de Madrid) y cada fuente con su propia frecuencia.

### F3. Análisis de documentos
Descarga las bases (PDF, DOCX, HTML) y extrae importe máximo por empresa, intensidad, duración, plazo,
participación individual o en consorcio y complejidad administrativa. Primero con reglas deterministas y,
opcionalmente, con IA, cuyas respuestas sólo se aceptan si la cita literal aparece en el documento.

### F4. Elegibilidad
Comprueba, para Artisca o para un cliente: concurrencia abierta (o línea permanente), tipo de beneficiario, ámbito
geográfico (incluida la necesidad de sede o centro en otra comunidad), plazo, consorcio, sector excluido, tamaño de
empresa y fuente oficial. Resultado: `elegible`, `probable`, `a confirmar` o `no elegible`, con el detalle de cada
comprobación.

### F5. Puntuación (0–100) y prioridad
Combina encaje presupuestario (10–100 k€/año preferente, hasta 150 k€ excepcional, > 200 k€ baja prioridad),
modalidad, encaje tecnológico, participación, complejidad, elegibilidad y plazo. Aplica topes (no elegible ≤ 15,
cerrada ≤ 10, > 200 k€ ≤ 40). Cada puntuación muestra sus componentes, la confianza de los datos y una
recomendación en texto.

### F6. Deduplicación y versiones
Detecta la misma convocatoria publicada en varias fuentes, enlaza pistas no oficiales con la oficial y guarda cada
cambio (p. ej. ampliación de plazo) como versión, con el detalle de lo que cambió.

### F7. Notificaciones
Alertas de nuevas oportunidades de prioridad alta, cambios relevantes y plazos próximos, y un resumen semanal (lunes
08:00). Canales: correo SMTP, Slack o, si no hay canal, fichero. Sin envíos duplicados.

### F8. Seguimiento y aprendizaje
El usuario marca cada oportunidad (`interesa`, `preparando`, `presentada`, `ganada`, `perdida`, `descartada`). Esas
decisiones ajustan la prioridad de oportunidades parecidas, con un máximo de ±10 puntos y explicación visible.

### F9. Ayudas para clientes
- **Tipos de cliente** (`config/client_segments.yaml`): industria de Cantabria y Asturias, agroalimentaria de
  Cantabria, comercio y servicios de Cantabria y Asturias. Para cada uno: ayudas vigentes con encaje, por qué le
  interesa y si la ficha menciona subcontratación o servicios externos.
- **Clientes concretos** (opcional): perfil con región, tamaño, sector y temas, guardado en la base de datos (no en
  el repositorio).

### F10. Informes
Informes en Markdown publicados en el panel: ayudas caducadas con posible recurrencia en 2027, ayudas estatales
abiertas (con el CDTI) y retos de empresas privadas.

## 5. Pantallas del panel

| Pestaña | Contenido |
| --- | --- |
| **Ayudas abiertas e informes** | Lista en vivo de lo que admite solicitudes (filtro «Sólo CDTI», búsqueda, CSV); sección «Retos de empresas privadas»; informes desplegables |
| **Oportunidades** | Tabla filtrable (puntuación, importe, modalidad, tipo, ámbito, organismo, complejidad, estado, elegibilidad, fechas, seguimiento) y ficha con datos, evidencias, checks y puntuación explicada |
| **Para tus clientes** | Selector de tipo de cliente, motivo, tabla de ayudas con subcontratación; clientes concretos |
| **Fuentes** | Registro de fuentes con su salud y nota de acceso; revisión y activación de candidatas |
| **Ejecuciones** | Historial de rastreos con elementos vistos, nuevos, actualizados y errores |
| **Configuración** | Rango presupuestario, pesos de la puntuación y perfil de empresa (lectura) |

## 6. Flujos principales

1. **Rastreo diario**: planificador → cada fuente vencida en un proceso propio → normalizar → analizar documentos →
   deduplicar/versionar → elegibilidad → puntuación → encaje de clientes → notificaciones.
2. **Revisión semanal**: el responsable abre «Ayudas abiertas», filtra por prioridad, abre la ficha, comprueba las
   evidencias y marca el seguimiento.
3. **Preparación comercial**: el comercial elige un tipo de cliente, revisa las ayudas con subcontratación y
   descarga el CSV para la visita.
4. **Alta de fuente**: se añade al YAML como `candidate` → se implementa y valida su conector → se revisan las
   condiciones de uso → se activa desde el panel.

## 7. Reglas de negocio

- No inventar convocatorias, importes, fechas ni requisitos: lo que no consta queda «desconocido».
- Citar siempre la fuente oficial y conservar el documento original (evidencia con SHA-256).
- Respetar las condiciones de uso de cada fuente: ritmo bajo por host, `robots.txt`, User-Agent identificable,
  caché.
- El contenido de webs y PDF son datos no confiables, nunca instrucciones.
- No confundir el presupuesto total o del consorcio con el importe individual.
- Las líneas de concesión directa abiertas todo el año (CDTI) son oportunidades abiertas; las nominativas no.
- Las fichas curadas y los agregadores privados son «pendiente de verificar» hasta comprobarlos.
- Las ventanas futuras estimadas (recurrencia, retos 2027) se muestran como texto, nunca como fecha.

## 8. Fuera de alcance

- Presentación de solicitudes o envío de documentación.
- Fuentes que exigen iniciar sesión o prohíben la reutilización (p. ej. PYDE).
- Webs que bloquean el acceso automatizado (cdti.es, red.es, INCIBE): se usan vías alternativas (BDNS).
