# Avisos de terceros

RiesgoGIS se distribuye bajo GPL-3.0-or-later (ver [LICENSE](LICENSE)). Incluye o se basa en el trabajo de
terceros que se reconoce aquí.

## Métodos y modelos

| Elemento | Origen | Cómo se usa |
|---|---|---|
| Sistema de combustibles **Kitral** (coeficientes y ecuaciones de velocidad, humedad, viento y pendiente) | Implementación en [Cell2Fire-W](https://github.com/fire2a/C2F-W), Fire2a, Universidad de Chile (GPL-3.0) | Ecuaciones reescritas en Python en `core/fuego.py`; no se copia código. La equivalencia CONAF→Kitral es propia de RiesgoGIS. |
| Ajuste del viento al relieve | Liston, G. E. y Elder, K. (2006). *A Meteorological Distribution System for High-Resolution Terrestrial Modeling (MicroMet)*. J. Hydrometeorology 7: 217–234 | Ecuaciones implementadas en `core/fuego.py` (`VientoRelieve`). |
| Probabilidad de aluvión post-incendio | Staley et al. (2016, 2017), modelo M1 del USGS | `core/motores/aluvion.py` |
| Velocidad peatonal | Tobler (1993); Weidmann (1993); Fruin (1971) | `core/evacuacion.py` |
| HAND | Rennó et al. (2008); Nobre et al. (2011) | `core/hidrologia.py` |

## Iconos

Los iconos de `riesgogis/icons/` son propios, salvo estas formas, derivadas de
[Material Icons](https://github.com/google/material-design-icons) de Google (licencia Apache 2.0,
compatible con GPL-3.0):
- la llama de `incendio_menu.svg`, `incendio_interfaz.svg`, `incendio_propagacion.svg` y
  `aluvion_postincendio.svg` (icono *whatshot*);
- la casa de `incendio_interfaz.svg` (icono *home*).

## Imagen «Acerca de»

`riesgogis/img/acerca.jpg` es una lámina descriptiva del proyecto. Contiene el logotipo de QGIS, marca de la
QGIS Association, usado solo para indicar compatibilidad. Antes de publicar en plugins.qgis.org conviene
revisar las [pautas de uso de la marca QGIS](https://qgis.org/) o retirar el logotipo.

## Fuentes de datos (no incluidas: se descargan al usarlas)

Cada reporte indica la licencia del dato usado en su tabla «Fuentes y trazabilidad».

| Fuente | Licencia o condiciones |
|---|---|
| Copernicus DEM GLO-30 | Licencia Copernicus DEM (uso libre con atribución) |
| GEM-15 (Google Research) | CC-BY 4.0 — «This dataset is produced by Google» |
| Sentinel-1 / Sentinel-2 (Copernicus, vía Microsoft Planetary Computer) | Datos Copernicus Sentinel, uso libre |
| Open-Meteo | CC-BY 4.0 |
| NASA FIRMS (VIIRS, MODIS) | Datos abiertos de la NASA |
| OpenStreetMap | ODbL 1.0 — © colaboradores de OpenStreetMap |
| Huellas de edificios de Microsoft | ODbL 1.0 |
| CONAF, catastro de vegetación (IDE Minagri / CIREN) | Condiciones de la fuente |
| SHOA, cartas de inundación por tsunami (vía BCN) | Condiciones de la fuente |
| SERNAGEOMIN | Condiciones de la fuente |
| INE, Censo 2024 | Condiciones de la fuente |
