# RiesgoGIS — Estándar de datos v0.1 (complemento 0.2.0)

RiesgoGIS analiza información de **cualquier fuente** bajo un mismo modelo. Toda fuente se
convierte en una **Capa** con **metadatos obligatorios**, se alinea a una **grilla común** y es
procesada por **motores** intercambiables. Cada resultado queda trazado hasta sus fuentes.

## 1. Arquitectura

```
 Fuentes                 Adaptadores              Modelo común            Motores                 Salidas
 ───────                 ───────────              ────────────            ───────                 ───────
 Copernicus DEM  ─┐      copernicus_dem   ─┐                              aluvion_postincendio    GeoTIFF + .qml
 Sentinel-2      ─┤      sentinel2_dnbr   ─┤      Capa + Metadato         inundacion_hand         resultados.gpkg
 OpenStreetMap   ─┼──▶   osm_exposicion   ─┼──▶   en grilla común   ──▶   tsunami_cota      ──▶   rg_capas / rg_ejecuciones
 LiDAR / catastro─┤      raster_local     ─┤      (EPSG UTM, 30 m)        (nuevos motores…)       reporte.md / resumen.json
 SHOA / SERNAGEOMIN / PRC vector_local    ─┘                                                       capas en QGIS
```

* **Adaptador**: traduce una fuente al modelo común. Sumar una fuente = escribir un adaptador.
* **Motor**: declara sus insumos y parámetros; la interfaz de QGIS y la línea de comandos se
  generan solas a partir de esa declaración.
* **Adaptadores incluidos:** `copernicus_dem`, `sentinel2_dnbr`, `osm_exposicion`, `osm_agua`,
  `ms_edificios`, `exposicion_auto`, `shoa_tsunami`, `sernageomin_peligros`, `conaf_usos`,
  `arcgis_rest` (cualquier capa ArcGIS REST por URL), `raster_local`, `vector_local`.
* **Tolerancia:** un insumo opcional cuya fuente falla se registra como aviso y el análisis continúa.
* **Fuente oficial primero**: si se entrega la capa oficial (carta SHOA, zona inundable del PRC,
  mapa SERNAGEOMIN), prevalece sobre el modelo y se marca como clase *Oficial*.

## 2. Categorías (marco de Sendai / UNDRR)

| Categoría | Contenido | Ejemplos |
|---|---|---|
| `amenaza` | Fenómeno potencialmente dañino | dNBR, HAND, cartas de inundación, quebradas |
| `exposicion` | Elementos que pueden ser afectados | edificios, predios, redes FTTH/eléctricas, equipamiento |
| `vulnerabilidad` | Susceptibilidad al daño | vegetación (CONAF), materialidad, población |
| `base` | Insumos neutros | DEM, imágenes |
| `resultado` | Productos de un motor | probabilidad, zonas de impacto, clases |

## 3. Metadato obligatorio de cada capa

| Campo | Tipo | Obligatorio | Descripción |
|---|---|---|---|
| `nombre` | texto sin espacios | sí | identificador (`dem`, `dnbr`, `exposicion`, `oficial`…) |
| `categoria` | dominio §2 | sí | |
| `tipo` | `raster` \| `vector` | sí | |
| `fuente` | texto | sí | organismo o producto (ej. *SHOA – Carta de Inundación por Tsunami*) |
| `titulo` | texto | | nombre legible |
| `url` | texto | | origen exacto o ruta |
| `fecha_dato` | ISO 8601 | | fecha de los datos, **no** de descarga |
| `fecha_acceso` | ISO 8601 | | cuándo RiesgoGIS obtuvo o leyó el dato (automático) |
| `resolucion_m` | número | | tamaño de celda o escala equivalente |
| `unidad` | texto | | m, grados, probabilidad, clase… |
| `licencia` | texto | | |
| `confianza` | `alta` \| `media` \| `baja` | sí | alta: oficial/medida; media: modelada; baja: supuesta o colaborativa |
| `oficial` | booleano | | proviene de un organismo competente |
| `descripcion` | texto | | limitaciones conocidas |

## 4. Tablas de trazabilidad en `resultados.gpkg`

* **`rg_capas`**: una fila por capa usada (`rol = insumo`) o producida (`rol = salida`), con
  todos los campos del §3 y la ruta del archivo.
* **`rg_ejecuciones`**: fecha, motor, versión del estándar, área (WGS84), EPSG, resolución,
  parámetros (JSON), fuentes elegidas (JSON), resumen (JSON) y avisos.

Con estas dos tablas cualquier cifra del reporte puede rastrearse hasta su fuente y repetirse.

* **`trazabilidad.json`** (junto a los resultados): versión de RiesgoGIS y del entorno, naturaleza y
  referencias del método, parámetros, fuentes, fecha de acceso a cada dato y **huella SHA-256** de cada
  archivo de entrada y de salida. Ver la regla de oro en `docs/PRINCIPIOS.md` del repositorio.

## 5. Grilla común

* CRS: UTM WGS84 de la zona del área (en Chile continental central, EPSG:32719).
* Resolución por defecto: 30 m (configurable; con LiDAR use 1–5 m).
* Todos los rasters de entrada se reproyectan a esta grilla; los vectores se transforman al vuelo.

## 6. Clases de salida

| Motor | Raster de clases | Valores |
|---|---|---|
| inundacion_hand | `susceptibilidad_inundacion` | 1 Baja · 2 Media · 3 Alta · 4 Oficial |
| tsunami_cota | `exposicion_tsunami` | 1 Baja · 2 Media · 3 Alta · 4 Oficial |
| aluvion_postincendio | `prob_aluvion_r15_*`, `zona_impacto_r15_*`, `peligro_oficial` | probabilidad 0–1 · zona 1 · oficial 1 |
| incendio_interfaz | `peligro_incendio` | 1 Baja · 2 Media · 3 Alta · 4 Muy alta |

## 7. Cómo sumar una fuente o un motor

```python
# Adaptador (riesgogis/core/adaptadores/mi_fuente.py, importarlo en adaptadores/__init__.py)
@adaptador("sernageomin_remocion", "vector", "SERNAGEOMIN – peligro de remoción en masa")
def sernageomin(ctx, nombre, insumo, ruta, **op):
    meta = Metadato(nombre=nombre, categoria="amenaza", tipo="vector",
                    fuente="SERNAGEOMIN", confianza="alta", oficial=True, url=ruta)
    return Capa(meta, ruta=ruta)

# Motor (riesgogis/core/motores/mi_motor.py, importarlo en motores/__init__.py)
@registrar
class MiMotor(Motor):
    id = "mi_motor"; titulo = "…"; grupo = "…"
    insumos = [Insumo("dem", "DEM", "base", "raster", "copernicus_dem")]
    parametros = [Parametro("umbral", "Umbral", "float", 1.0)]
    def ejecutar(self, ctx, salida):
        dem = ctx.obtener("dem").datos
        salida.raster("resultado", dem > ctx.param("umbral"), "Resultado", estilo="zona", dtype="uint8", nodata=0)
        return Resultado(self.id, resumen={...}, reporte_md="…")
```

> RiesgoGIS es una herramienta de **screening de susceptibilidad**. No reemplaza los estudios
> fundados de riesgo exigidos por la OGUC ni la cartografía oficial (SHOA, SERNAGEOMIN, SENAPRED,
> DOH, instrumentos de planificación).
