# Fuentes e interfaces oficiales

Investigación realizada el 25-nov-2026 con peticiones reales. Regla: **interfaz oficial estructurada antes que
scraping**; el scraping HTML/Playwright solo cuando no exista alternativa y las condiciones de uso lo permitan.

## Tier 1 — implementadas y verificadas (MVP)

### BDNS – Sistema Nacional de Publicidad de Subvenciones (prioridad 1)
- **Interfaz oficial**: API REST pública, especificación OpenAPI en
  `https://www.infosubvenciones.es/bdnstrans/estaticos/doc/snpsap-api.json`.
- Endpoints usados:
  - `GET /bdnstrans/api/convocatorias/busqueda` — `page, pageSize, order, direccion, vpd=GE, descripcion,
    descripcionTipoBusqueda, fechaDesde, fechaHasta (dd/mm/aaaa), tiposBeneficiario, finalidad, instrumentos,
    regiones, organos, tipoAdministracion (C/A/L/O), mrr, ayudaEstado`.
  - `GET /bdnstrans/api/convocatorias?numConv=&vpd=GE` — detalle: `presupuestoTotal`, `fechaInicioSolicitud`,
    `fechaFinSolicitud`, `textInicio/textFin` (plazos relativos), `abierto`, `tipoConvocatoria`, `instrumentos`,
    `tiposBeneficiarios`, `regiones` (NUTS), `sectores`, `sedeElectronica`, `urlBasesReguladoras`, `documentos`.
  - `GET /bdnstrans/api/convocatorias/documentos?idDocumento=` — descarga de PDF/DOCX.
  - Catálogos: `/beneficiarios` (3 = PYME y personas físicas con actividad económica), `/finalidades`
    (17 I+D+i, 13 Industria y energía, 14 Comercio/turismo/pymes, 18 Otras económicas), `/instrumentos`
    (1 subvención, 2 préstamo, 4 garantía, 5 ventaja fiscal, 6 financiación riesgo), `/regiones`.
- Volumen: ~6.600 convocatorias/mes sin filtrar; con PYME + finalidad 17 ≈ 140/mes.
- Limitaciones observadas: no publica importe por beneficiario (se obtiene de las bases), muchos plazos son
  relativos ("2 meses desde la publicación en el BOC"), una misma resolución aparece en varias líneas (una por
  régimen de minimis) y abundan concesiones directas nominativas (filtradas por el Eligibility Checker).
- Condiciones: aviso legal de reutilización; la AGE puede restringir el acceso ante uso abusivo → ritmo de 1 s,
  caché 1 h en búsquedas y 7 días en documentos.

### EU Funding & Tenders Portal (SEDIA Search API)
- `POST https://api.tech.ec.europa.eu/search-api/prod/rest/search?apiKey=SEDIA&text=***&pageSize=&pageNumber=`
  con multipart `query` (bool/terms), `languages` (`["en"]`), `sort`.
- `type`: `1`/`2` topics de subvención; `8` *competitive calls* (open calls para terceros = cascade funding/FSTP).
  `status`: `31094501` próxima, `31094502` abierta, `31094503` cerrada.
- Metadatos (listas): `identifier`, `title`, `callTitle`, `callIdentifier`, `deadlineDate` (varios cortes),
  `startDate`, `budgetOverview` (JSON con `minContribution/maxContribution` **por proyecto**, `expectedGrants`,
  `budgetYearMap`), `typesOfAction`, `keywords`, `crossCuttingPriorities`; para tipo 8: `budget` (total de la open
  call), `projectAcronym`, `projectName`, textos HTML (`furtherInformation`, `beneficiaryAdministration`, `duration`).
- Hallazgo de calidad: hay competitive calls con `status=open` y plazo vencido → el estado se recalcula.
- Las competitive calls se publican en el portal pero **no son acciones de la UE**: las gestiona el consorcio del
  proyecto; el enlace oficial lleva a la ficha del portal y desde ella a la web del proyecto.

### Cascade Funding Hub (cascadefunding.eu) — agregador privado
- WordPress REST pública: `GET /wp-json/wp/v2/posts?categories=10&per_page=&page=&_fields=…` (categoría
  `open-calls`); también RSS `/feed/`. `robots.txt` sólo excluye `/wp-admin/`.
- Tratamiento: **pista** (`lead_only=true`), todos los datos `estimated`, se guarda el mínimo (metadatos, cifras
  clave, enlace oficial) y se vincula con la convocatoria oficial de F&T cuando coincide (Deduplication Engine).
- Pendiente: revisión jurídica de sus condiciones (`/legal-disclaimer/`) antes de uso intensivo.

## Tier 2-4 — registradas como candidatas (activación progresiva)

| Fuente | Interfaz preferente a investigar | Notas |
|---|---|---|
| BOE | API de datos abiertos (sumario diario XML/JSON) | sección III / anuncios de ayudas; complementa BDNS |
| CDTI, Red.es, AEI, ENISA, INCIBE, IPYME | BDNS (muchas convocatorias ya están) + RSS/HTML | evaluar solapamiento con BDNS antes de rastrear |
| PLACE (Plataforma de Contratación del Sector Público) | ficheros ATOM de sindicación | filtrar CPV TIC y CPI/consultas preliminares |
| TED | API de búsqueda v3 (`api.ted.europa.eu`) | CPV 72*, 48*, 73*; procedimientos de innovación |
| IGAPE, GAIN, DOG | BDNS + RSS del DOG | autonómicas (región configurable) |
| EIC, Digital Europe, Eureka/Eurostars, Innowwide | F&T Portal ya cubre topics y partenariados | Innowwide ya aparece como competitive call |
| NLnet / NGI | feed/HTML de convocatorias NGI Zero | cascade periódico, importes pequeños (encaje alto) |
| EIT, ESA, Interreg, EEN, ICEX, EOI, ONE | HTML | Playwright sólo si el contenido se genera en cliente |

Proceso de alta: investigar interfaz → revisar condiciones de uso → implementar conector + fixtures reales →
pruebas → activar (`PATCH /sources/{key}?status=active&terms_reviewed=true`) → vigilar calidad 2 semanas.


## Cantabria y Asturias (vía BDNS)

Las ayudas del Gobierno de Cantabria (todas las consejerías y entes: SODERCAN, ICAF...), de la Cámara de Comercio
de Cantabria, del Principado de Asturias (consejerías, SEKUENS, FICYT, ASTUREX), de la SRP y de las Cámaras de
Oviedo, Gijón y Avilés se publican en la BDNS. Se rastrean con el mismo conector `bdns`, filtrando por los códigos
de órgano convocante (`organ_ids`, obtenidos de `/organos?idAdmon=A|O`). La API no incluye los órganos
dependientes al filtrar por el padre, por eso se listan todos. Fuentes: `bdns_cantabria`, `bdns_asturias`.

Asturias figura como región secundaria (`additional_regions_nuts2` en el perfil): sus convocatorias aparecen
como "a confirmar", porque las ayudas autonómicas suelen exigir sede o centro de trabajo en la comunidad.

## CDTI y ayudas estatales abiertas (30/12/2026)

- **cdti.es bloquea el acceso automatizado** (muro anti-bots). Las líneas del CDTI se obtienen de la BDNS
  (fuente `bdns_cdti`, órgano 1768) y se conserva sólo la edición más reciente de cada línea.
- Las líneas permanentes (Proyectos de I+D, LIC, Crecimiento de empresas innovadoras, LIEE) figuran en la BDNS como
  «concesión directa – instrumental» con `abierto=true`: se tratan como **abiertas todo el año** (`is_rolling`) y no
  se descartan como nominativas. Las nominativas («a favor de», «aportación al…», «a la Fundación…») sí se descartan.
- `bdns_estatal_abiertas` recorre 14 meses de convocatorias del Estado para pymes y guarda sólo las que siguen abiertas.
- `curated` (config/curated_calls.yaml): modalidades sin ficha propia en la BDNS (Mi Primer Proyecto CDTI,
  Transferencia Cervera, Eurostars). Se marcan «pendiente de verificar» (`lead_only`) hasta comprobarlas.
- El resultado de la comprobación de acceso a cada fuente candidata está en su campo `notes` (pestaña Fuentes).

## Retos de empresas privadas

- Fuente `retos_privados` (config/curated_challenges.yaml): Xtela, ANCES Open Innovation, ACCIONA I'MNOVATION, Sacyr
  iChallenges, Repsol, ONCE Innova, BAT Bizkaia, EDP Energy Starter e Iberdrola PERSEO.
- No hay base de datos oficial: las fichas se mantienen a mano. Mientras un programa no publique su edición de 2027
  no se ponen fechas; la ventana estimada va como texto. Al publicarse, añadir `open_date`/`deadline` reales.
