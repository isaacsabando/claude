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

## Despliegue en un servidor con Portainer

1. Stacks → **Add stack** → nombre `funding-radar` → método **Repository**.
2. Repository URL: `https://github.com/isaacsabando/claude` · Reference: `refs/heads/main` · Compose path: `docker-compose.yml`.
   Si el repositorio es privado, activar **Authentication** con un usuario de GitHub y un *personal access token* (no la contraseña).
3. **Environment variables** (mínimo): `POSTGRES_PASSWORD`, `FR_DASHBOARD_PASSWORD`, `FR_BIND_ADDRESS=0.0.0.0`
   y, si el puerto 8501 está ocupado, `FR_DASHBOARD_PORT`. Opcionales: las de `.env.example` (SMTP, Slack, IA...).
4. **Deploy the stack**. Portainer descarga la imagen `ghcr.io/isaacsabando/claude:latest`, que publica el workflow
   `.github/workflows/docker-publish.yml` en cada push a `main` (el servidor no construye nada; la imagen debe ser pública
   en GitHub → Packages, o añadir el registro ghcr.io con un token en Portainer → Registries).
5. Panel: `http://<servidor>:<FR_DASHBOARD_PORT>`. La API queda publicada sólo en `127.0.0.1` del servidor.
   Para exponerlo en Internet, ponerlo detrás del proxy inverso con HTTPS; nunca sin `FR_DASHBOARD_PASSWORD`.
6. Primer rastreo inmediato: Containers → `funding-radar-worker-1` → **Console** (`/bin/sh`) → `funding-radar crawl`.
7. Actualizar: Stack → **Pull and redeploy** marcando *Re-pull image* (o activar *GitOps updates*).

En Portainer no se monta `./config` (eso lo hace `docker-compose.override.yml` sólo en local): los pesos y tramos de
puntuación se cambian en la pestaña **Configuración** del panel (se guardan en BD); el perfil de empresa, editando
`config/company_profile.yaml` en el repositorio y redesplegando (o con `PATCH /config/company` en la API).

## Memoria

El rastreo está diseñado para funcionar con poca RAM, aunque tarde más:

- **Un proceso por tarea y por fuente.** El contenedor `worker` sólo planifica; cada tarea (`crawl`, `rescore`...)
  y, dentro del rastreo, cada fuente se ejecuta en un proceso hijo que termina al acabar. Así toda la memoria
  usada vuelve al sistema y no se acumula de un día para otro. Las fuentes se procesan una detrás de otra.
- **PDF página a página.** Cada página se libera tras extraer su texto (antes ~6 MB por página quedaban en
  memoria). Se leen como máximo 150 páginas o 600.000 caracteres por documento; si se corta, queda un aviso.
- **Descargas acotadas** a `FR_HTTP_MAX_BYTES` (30 MB por defecto), en streaming.
- **Deduplicación y recálculo sin cargar toda la base de datos**: la búsqueda de duplicados lee sólo columnas
  ligeras por lotes y el recálculo diario procesa lotes de 200.
- **Límites por contenedor** (`FR_*_MEM_LIMIT`): por defecto ~3,5 GB en total (worker 1,5 GB, API 512 MB,
  panel 768 MB, PostgreSQL 768 MB con configuración para poca memoria). Si un contenedor supera su límite,
  Docker reinicia sólo ese contenedor y el resto del servidor no se ve afectado.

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

## Clientes: a qué ayudas puede optar cada uno

En el panel, pestaña **Clientes**, se da de alta cada cliente con su comunidad autónoma, tamaño, actividad y temas de
interés. Al guardar, Funding Radar cruza su perfil con todas las convocatorias vigentes y muestra las que encajan,
con los requisitos que conviene revisar y un CSV descargable.

- Los perfiles se guardan en la base de datos (tablas `client_profiles` y `client_matches`), nunca en `config/`:
  el repositorio es público y no debe contener datos de clientes. Sólo se piden datos de encaje, no CIF ni contacto.
- El encaje se recalcula solo tras cada rastreo y cada madrugada (`funding-radar match-clients`).
- Se usan las mismas reglas de elegibilidad y puntuación que para la empresa, con los datos del cliente. El feedback
  de la empresa no se aplica a los clientes.
- Sólo aparecen ayudas de las fuentes activas (Estado, Cantabria, Asturias y UE). Para clientes de otras comunidades
  hay que añadir una fuente BDNS con sus órganos (como `bdns_cantabria` en `config/sources.yaml`).
- API: `PUT /clients/{clave}`, `GET /clients`, `GET /clients/{clave}/matches`, `POST /clients/{clave}/rematch`,
  `DELETE /clients/{clave}`.

### Sobre PYDE (pyde.es)

No se integra como fuente: su localizador de ayudas está en el área privada, sus datos proceden de la BDNS (que
Funding Radar ya consulta directamente) y su aviso legal prohíbe ceder credenciales y reutilizar sus contenidos con
fines comerciales. Sigue siendo útil como herramienta complementaria para cada cliente, con su Oficina Acelera Pyme.

## Ayudas abiertas, informes y «Para tus clientes»

- Pestaña **Ayudas abiertas e informes**: lista en vivo de lo que admite solicitudes (con filtro «Sólo CDTI») y los
  informes de `reports/*.md`. Los informes van en el repositorio, que es **público**: no poner datos de clientes.
- Pestaña **Para tus clientes**: tipos de cliente de `config/client_segments.yaml` (industria, agroalimentaria,
  comercio/servicios de Cantabria y Asturias) evaluados contra las ayudas vigentes, con el motivo por el que les
  interesa y si la ficha menciona subcontratación. Se recalculan tras cada rastreo (`match-clients`).
