# RiesgoGIS

**Análisis de amenazas naturales y exposición de la población para QGIS, con datos abiertos de Chile.**

[![Pruebas](https://github.com/reyesluis4-png/riesgogis/actions/workflows/pruebas.yml/badge.svg)](https://github.com/reyesluis4-png/riesgogis/actions/workflows/pruebas.yml)
[![Licencia: GPL v3+](https://img.shields.io/badge/licencia-GPL--3.0--or--later-blue.svg)](LICENSE)
![QGIS 3.22–4.x](https://img.shields.io/badge/QGIS-3.22%E2%80%934.x-589632.svg)
![Estado: experimental](https://img.shields.io/badge/estado-experimental-orange.svg)

> *English summary:* RiesgoGIS is a QGIS plugin (3.22–4.x) for screening-level natural hazard and
> exposure analysis in Chile using open data: wildfire (CONAF wildland-urban interface, Kitral fire spread
> with hourly wind, NASA FIRMS restart and a 10-member ensemble), tsunami (inundation and pedestrian
> evacuation), post-fire debris flows and floods (USGS M1, HAND, Sentinel-1 radar), and a multi-hazard
> summary by city block with 2024 Census population and emergency response times. The user interface and
> documentation are in Spanish. Contributions are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md).

RiesgoGIS responde tres preguntas sobre un área: **dónde** puede ocurrir un evento, **a quién**
alcanza (personas, mayores de 60, viviendas, personas con dificultad para moverse) y **cuánto tiempo**
hay para responder. Cada resultado deja trazadas sus fuentes, fechas, licencias y parámetros.

> ⚠️ Herramienta de **evaluación preliminar y de escenarios**. No reemplaza los estudios fundados de riesgo,
> la cartografía oficial ni las instrucciones de SENAPRED, CONAF, SHOA o la autoridad competente.

## Qué incluye

| Módulo | Órdenes |
|---|---|
| Incendios forestales | Interfaz urbano-forestal (catastro CONAF) · Propagación Kitral con viento hora a hora, reinicio desde focos NASA FIRMS y conjunto de 10 simulaciones · Condiciones meteorológicas y de vegetación |
| Tsunamis | Susceptibilidad por cota y distancia a la costa (contrastada con la carta SHOA) · Evacuación peatonal animada |
| Aluviones e inundaciones | Aluvión post-incendio (USGS M1 + Melton) · Pronóstico hora a hora · Inundación fluvial (HAND) · Cuencas aportantes a puntos críticos · Inundación observada con radar Sentinel-1 |
| Análisis integrado y respuesta | Resumen multiamenaza por manzana (Censo 2024) · Tiempo de respuesta de bomberos, salud y policía · Información oficial SENAPRED por elemento expuesto |

Fuentes por defecto: Copernicus DEM, GEM-15 (Google), Sentinel-1/2, Open-Meteo, NASA FIRMS,
OpenStreetMap, huellas de edificios de Microsoft, CONAF (IDE Minagri), SHOA (BCN), SERNAGEOMIN e INE.
Cualquier insumo se puede reemplazar por una capa propia. Solo requiere GDAL y numpy, que vienen con QGIS.

El manual de uso está en [`riesgogis/README.md`](riesgogis/README.md) y el estándar de datos en
[`riesgogis/ESTANDAR.md`](riesgogis/ESTANDAR.md).

## Instalar

1. Descargue `riesgogis_<versión>.zip` desde [Releases](https://github.com/reyesluis4-png/riesgogis/releases).
2. QGIS → *Complementos → Administrar e instalar complementos → Instalar a partir de ZIP*.
3. Active *Mostrar complementos experimentales* si QGIS lo pide.

## Regla de oro: cada resultado se puede justificar

Cada ejecución deja registro de qué datos se usaron, de quién, de qué fecha y con qué método, junto
con las huellas SHA-256 de entradas y salidas (`trazabilidad.json`). Los reportes **describen, no
califican**: dicen qué ubica el modelo dentro de qué zona y con qué datos, y nunca califican la seguridad
ni el cumplimiento normativo de una instalación, empresa o institución. Ver
[docs/PRINCIPIOS.md](docs/PRINCIPIOS.md).

## Qué tan bien funciona

Los modelos se validan contra eventos reales y los resultados se publican aunque no sean favorables:

- **Propagación de incendios** (Viña del Mar y Villa Alemana, 2-feb-2024, contra focos VIIRS/MODIS):
  - **A ciegas desde la ignición** subestima la fase explosiva inicial.
  - **Con reinicio desde focos satelitales** a las 16:30, el índice Dice a 11 h sube de 0,33 a 0,51.
  - **Zona de alerta del conjunto de 10 simulaciones:** cubre más del área que realmente se quemó que una
    sola corrida, a cambio de marcar más superficie.
  - **Lo que no alcanza:** el avance nocturno a través de la ciudad. En Kitral lo urbano no arde y el
    modelo no tiene pavesas.
- **Inundación observada con radar** (Licantén, junio de 2023): detecta 6,2 km² inundados con la pasada
  Sentinel-1 del 26 de junio, 2–3 días después del máximo.

Además, las piezas de cálculo se verifican contra soluciones exactas y contra QGIS
([docs/validacion](docs/validacion/README.md)):

- **Dirección de avance del fuego:** error mediano de 1,5–2,3° contra la solución exacta del modelo.
- **Hidrología D8:** dirección de flujo y cuenca aportante comparadas celda a celda con los algoritmos
  nativos de QGIS 4.4 en cada ejecución de la integración continua: 0 celdas distintas
  ([resultado en QGIS 4.4.0](docs/validacion/qgis_44.md)).

Los detalles están en los reportes de validación de cada versión (sección *Releases*).

## Colaborar

RiesgoGIS es software libre y busca aportes, especialmente:
- **casos de validación** con datos reales (perímetros de incendios, inundaciones, evacuaciones);
- **nuevas fuentes de datos** chilenas y adaptadores;
- **mejoras de los modelos**, como la propagación casa a casa y las pavesas;
- **revisión técnica** por especialistas, y documentación.

Lea [CONTRIBUTING.md](CONTRIBUTING.md), la [hoja de ruta](ROADMAP.md) y el
[código de conducta](CODE_OF_CONDUCT.md). Los temas marcados como *buen primer aporte* en
[Issues](https://github.com/reyesluis4-png/riesgogis/issues) son un buen punto de partida.

```bash
git clone https://github.com/reyesluis4-png/riesgogis.git
cd riesgogis
python3 -m pytest -q          # con el Python de QGIS; las pruebas de tests/qgis se omiten sin PyQGIS
```

## Licencia y créditos

- **Código:** [GNU GPL v3 o posterior](LICENSE). © 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores.
- **Terceros:** créditos y licencias de terceros (modelo Kitral de Fire2a, iconos derivados de Material
  Icons, fuentes de datos) en [NOTICE.md](NOTICE.md).
- **Datos:** los datos que el complemento descarga mantienen la licencia de su fuente, y cada reporte la
  indica.

Si usa RiesgoGIS en un trabajo, cítelo así:

> Reyes Zuñiga, L. y colaboradores (2026). *RiesgoGIS: análisis de amenazas naturales y exposición para QGIS*
> (versión 0.7.0) [software]. https://github.com/reyesluis4-png/riesgogis
