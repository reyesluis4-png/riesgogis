# RiesgoGIS 0.7.0 — complemento QGIS

Análisis de amenazas naturales y exposición con un estándar común de datos.
Base del producto construida a partir del piloto de aluvión Viña del Mar / Quilpué 2024.

## Instalar en QGIS
1. QGIS → *Complementos → Administrar e instalar complementos → Instalar a partir de ZIP*.
2. Elegir `riesgogis_0.7.0.zip` → *Instalar*. Al ser experimental, active *Mostrar complementos experimentales* si lo pide.
3. Aparece el menú **Complementos → RiesgoGIS**, un botón en la barra y el grupo **RiesgoGIS** en la caja de herramientas de Processing.

**Menú** (igual en el botón de la barra y, como grupos, en la caja de herramientas de Processing):

| Módulo | Herramientas |
|---|---|
| Incendios forestales | Interfaz urbano-forestal (CONAF) · Propagación de incendio (Kitral, viento horario) · Condiciones meteorológicas y vegetación (pronóstico) |
| Tsunamis | Susceptibilidad (cota y distancia a la costa) · Evacuación peatonal (animación) |
| Aluviones e inundaciones | Aluvión post-incendio (USGS M1 + Melton) · Pronóstico de aluvión (hora a hora) · Inundación fluvial (HAND) · Cuencas aportantes a puntos críticos · Inundación observada con radar (Sentinel-1) |
| Análisis integrado y respuesta | Resumen multiamenaza por manzana · Tiempo de respuesta de emergencia · Información oficial SENAPRED por elemento expuesto |
| (utilidades) | Separar capas de un GeoPackage · Estándar de datos y ayuda · Acerca de RiesgoGIS |

Los iconos son SVG de 24×24 en `icons/`; la tabla de módulos, etiquetas e iconos está en `interfaz.py`.

No requiere instalar nada con pip: usa solo GDAL y numpy, que vienen con QGIS (QGIS 3.22 a 4.x, Qt5 o Qt6).

## Motores incluidos
| Algoritmo | Qué hace | Insumos (vacío = fuente por defecto) |
|---|---|---|
| Aluvión post-incendio | Probabilidad USGS M1 por quebrada + Melton + zona de impacto; compara con el mapa oficial | DEM (Copernicus), dNBR (Sentinel-2), exposición, lagos (OSM), remoción en masa (SERNAGEOMIN) |
| Inundación fluvial (HAND) | Clases por altura sobre el cauce; la zona oficial prevalece | DEM, zona inundable (SERNAGEOMIN), lagos (OSM), exposición |
| Cuencas aportantes a puntos críticos | Lo que drena hacia cada punto: área, desnivel, Melton, pendiente, % quemado | DEM, puntos críticos (OSM o propios), dNBR opcional, lagos (OSM) |
| Tsunami (cota) | Bañera conectada al mar por franjas de cota; la carta oficial prevalece | DEM, carta de inundación SHOA (BCN), exposición |
| Incendio en interfaz urbano-forestal | Combustible × pendiente × exposición solar; edificios a 30/100/400 m; validación con cicatriz | DEM, catastro CONAF (IDE Minagri), exposición, dNBR opcional |
| Propagación de incendio con viento (Kitral) | Desde un punto de ignición y una hora: avance hora a hora con el modelo Kitral (combustibles desde el catastro CONAF), viento, humedad, temperatura y pendiente; frente animable, dirección de avance con flechas (QGIS 4.4+), hora de llegada a cada edificio y manzana; calibración opcional contra una cicatriz dNBR | DEM, catastro CONAF, meteorología Open-Meteo, exposición, manzanas, cicatriz opcional |

**Propagación Kitral:** coeficientes y ecuaciones del modelo Kitral según su implementación en
Cell2Fire-W de Fire2a (Universidad de Chile, GPL-3), reescritas en Python (no se copia código).
La equivalencia CONAF→Kitral es propia de RiesgoGIS. Es fuego superficial sin pavesas ni
coronamiento. A ciegas desde la ignición subestima la fase explosiva inicial; con reinicio desde
focos satelitales, el Kitral sin ajuste reprodujo bien el área nocturna de Viña del Mar 2024.
Úsese como escenario y pronóstico de corto plazo, no como predicción exacta.

**Reinicio con focos satelitales (FIRMS):** indique un CSV de NASA FIRMS (VIIRS 375 m o MODIS; descarga
gratuita en firms.modaps.eosdis.nasa.gov) y una hora en «Reiniciar con los focos observados hasta esta hora».
La simulación parte del área observada hasta esa hora (píxeles unidos y rellenos), sin punto de ignición, y el
reporte compara cada pasada posterior: Dice del área total, % del área nueva acertada y persistencia (suponer
que el fuego no avanza). Sin reinicio, los focos sirven solo para validar. En Viña del Mar 2024, reiniciar a las
16:30 llevó el Dice a 11 h de 0,33 (a ciegas) a 0,51, con el área casi exacta. Ver `reporte_reinicio_vina_2024.md`.

**Conjunto de simulaciones:** con «Conjunto de 10 simulaciones» la orden de propagación repite la
corrida con la dirección del viento ±15° y ±30° y la velocidad ×1 y ×1,5, y entrega `probabilidad_quema`,
`llegada_temprana` (percentil 20) y la población en la zona probable (≥ 50 %) y de alerta (≥ 10 %). En Viña
del Mar y Villa Alemana 2024 la zona de alerta cubrió entre 7 y 70 puntos más del área que realmente se quemó
que una sola corrida, marcando 1,6–1,8 veces más superficie. Ver `reporte_precision_incendios_0.7.0.md`.

**Elevación (DEM):** cada orden con DEM ofrece en QGIS «fuente si está vacío»:
Copernicus GLO-30 (30 m, superficie; por defecto), **GEM-15 terreno desnudo** o **GEM-15 superficie**
(Google Research, 15 m, CC-BY 4.0, experimental). GEM-15 se lee por ventanas desde sus COG públicos
(teselas de 1°, sin cuenta), sus huecos (agua, salares) se rellenan con Copernicus y el reporte indica
qué porcentaje se rellenó. Desde la línea de comandos: `--fuente dem=gem15_dtm`. En Quilpué–Villa
Alemana el DTM de GEM-15 difiere de Copernicus en −1,1 m de media (RMSE 2,6 m) y queda 2,7 m más bajo
bajo plantaciones (Copernicus incluye el dosel). Recomendado para cotas de tsunami y pendientes de
calles; para cotas absolutas, contraste con puntos de control.

**Población expuesta:** todas las órdenes aceptan una capa opcional de manzanas del Censo 2024
(`n_per`, `n_edad_60_mas`, `n_vp`, `n_dificultad_mover`) y reportan personas, mayores de 60,
viviendas y personas con dificultad para moverse en cada zona de amenaza (capa `poblacion_expuesta`).

### Resumen (grupo «Resumen»)
| Algoritmo | Qué hace |
|---|---|
| Resumen multiamenaza por manzana | Junta los resultados de tsunami, inundación, aluvión e incendio en cada manzana: nivel 0–3 por amenaza, índice (suma), ranking de manzanas prioritarias (índice × personas) y ficha comunal con población por amenaza |
| Tiempo de respuesta de emergencia | Minutos en vehículo desde el cuartel de bomberos, centro de salud y unidad policial más cercanos a cada manzana (red OSM, velocidad por tipo de vía y pendiente); isocronas de bomberos y manzanas expuestas «lejos de ayuda» |
| Información oficial SENAPRED por elemento expuesto | Para cada colegio, centro de salud u otro punto: área de evacuación por tsunami y punto de encuentro más cercano, peligro volcánico, volcán activo más cercano y recurrencia de incendios, reproducidos tal como los publica SENAPRED (sin modelar) |

### Evacuación (grupo «Costeras»)
| Algoritmo | Qué hace |
|---|---|
| Evacuación peatonal ante tsunami (animación) | Población de cada manzana bajo la cota segura (Censo 2024) camina a la zona segura por calles, veredas y escaleras de OSM; la velocidad depende de la pendiente (Tobler) y de la densidad (Weidmann), los tramos atochados forman cola y las rutas se recalculan cada minuto. El agua avanza desde la costa hasta el límite de la carta SHOA. Entrega personas, agua y congestión animables, % a salvo por manzana, tramos críticos (nivel de servicio Fruin) y `flujos_laboratorio_peatonal.csv` |

**Escenario para el Laboratorio Peatonal:** el algoritmo recorta la vía más congestionada (o
la indicada en «Vía para el escenario del Laboratorio Peatonal») con sus accesos y escribe
`laboratorio_<vía>.json`: corredores caminables como muros, escaleras y calles empinadas como
zonas lentas, fondo de relieve a escala, orígenes donde la gente entra a la ventana, destinos
donde sale o llega a la zona segura, y un flujo por minuto con las personas que el modelo de
ciudad hizo pasar. Se abre en el Laboratorio con «Importar escenario».

Insumos: manzanas con población (cartografía del Censo 2024 del INE, campo `n_per`; requerido),
DEM, carta SHOA y red OSM (incluye los puntos de encuentro de SENAPRED mapeados en OSM). Use una
resolución de 5 m. Parámetros clave: llegada de la primera ola, extensión máxima del agua, demora
de reacción, cota segura, destino (zona segura o puntos de encuentro) y multiplicador de población
para escenarios diurnos.

### Pronóstico (grupo «Pronóstico»)
| Algoritmo | Qué hace |
|---|---|
| Condiciones meteorológicas y de vegetación | Lluvia, viento, humedad, temperatura e isoterma 0 °C hora a hora (Open-Meteo); horas con regla 30-30-30; humedad actual de la vegetación (NDMI, Sentinel-2 más reciente) |
| Pronóstico de aluvión post-incendio | Probabilidad M1 por quebrada en cada hora con la lluvia pronosticada; la isoterma 0 °C descuenta el área con nieve; semáforo verde/amarillo/naranjo/rojo y hora del primer impacto por edificio |

### Observación satelital (grupo «Observación satelital»)
| Algoritmo | Qué hace |
|---|---|
| Inundación observada con radar | Agua presente en la pasada de Sentinel-1 (de día, de noche y con nubes) por detección de cambios contra 1–3 fechas secas de la **misma órbita**; excluye agua permanente, laderas y celdas altas sobre el cauce; valida el modelo HAND y cuenta expuestos. Acepta GeoTIFF SAR de otros proveedores (evento + referencia, en dB o potencia) |

Fuente por defecto: Sentinel-1 RTC (gamma0, 10 m, CC BY 4.0) de Microsoft Planetary Computer,
sin registro. Validación: en la crecida del Mataquito (Licantén, 26-jun-2023) detectó 6,2 km²
inundados, 86 % dentro de la clase «Alta» del modelo HAND.

**Animación:** las capas con campo `hora` (semáforo de quebradas, lluvia por punto, edificios
según su hora de impacto) quedan configuradas como temporales y el Controlador Temporal se ajusta
al período. Use ▶ en *Ver → Paneles → Controlador temporal*; para video, el botón
*Exportar animación* genera los cuadros PNG.

**Modos de meteorología:** `pronostico` (hasta 16 días), `historico` (pronósticos emitidos en
el pasado, para revisar eventos) y `observado` (reanálisis ERA5). Uso comercial de Open-Meteo:
defina la variable de entorno `OPENMETEO_APIKEY`; para un servidor propio, `RIESGOGIS_OPENMETEO_URL`.

**Exposición por defecto:** huellas de edificios de Microsoft (ODbL) + equipamiento crítico de
OSM (colegios, salud, bomberos, policía). Si Microsoft no está accesible se usa OSM completo.
Las huellas se guardan en caché en `~/.riesgogis_cache`.

**Fuentes que fallan no detienen el análisis:** si un servicio oficial no responde, el resultado
sale igual con un aviso en el reporte y en `rg_ejecuciones`.

En cada algoritmo puede reemplazar cualquier fuente por una capa del proyecto
(LiDAR, catastro municipal, red OptiGIS/ElectGIS, carta oficial…). El resultado se carga
en un grupo con simbología y queda en la carpeta elegida, con trazabilidad completa
(`rg_capas`, `rg_ejecuciones` dentro de `resultados.gpkg`). Ver `ESTANDAR.md`.

## Separar capas de un GeoPackage
*Complementos → RiesgoGIS → Separar capas de un GeoPackage…* lista las capas del archivo
(geometría, entidades, EPSG, campos), deja marcar cuáles copiar y pide la carpeta de salida.
Filtro opcional por atributo (`COMUNA = 'VALPARAÍSO'`; se aplica solo a las capas que tienen
esos campos) y por la extensión actual del mapa. También funciona suelto
(`herramientas/separar_gpkg.py` en el editor de la consola de Python) o en línea de comandos:
`python separar_gpkg.py CPV24.gpkg salida --capas Manzanas_CPV24 --where "CUT = '05101'"`.

## Uso sin QGIS (OSGeo4W Shell)
```
cd <carpeta que contiene riesgogis>
python -m riesgogis.cli listar
python -m riesgogis.cli aluvion_postincendio --aoi -71.565 -33.175 -71.355 -32.975 --salida res_aluvion
python -m riesgogis.cli tsunami_cota --aoi -71.60 -33.06 -71.48 -32.96 --salida res_tsunami --fuente oficial=carta_shoa.gpkg
```

## Pruebas
```
python tests/test_core.py          # sin red, datos sintéticos (motores de susceptibilidad)
python tests/test_adaptadores.py   # sin red, servidor ArcGIS y Microsoft simulados
python tests/test_pronostico.py    # sin red, Open-Meteo simulado (tormenta + frente frío)
python tests/test_qgis_pronostico.py <tmp>   # PyQGIS: capas temporales y filtro por hora
python tests/test_radar.py         # sin red, catálogo Sentinel-1 simulado
python tests/test_qgis_radar.py <tmp>        # PyQGIS: inundación observada
python tests/test_evacuacion.py    # sin red, ciudad sintética (escalera angosta vs. subida ancha)
python tests/test_qgis_evacuacion.py <tmp>   # PyQGIS: capas animables, un cuadro = una foto
python tests/test_poblacion.py     # sin red, población expuesta por zona
python tests/test_gem15.py         # sin red, teselas GEM-15, relleno con Copernicus, orden a 15 m
python tests/test_fuego.py         # sin red, ecuaciones Kitral, elipse, cortafuego, calibración, focos y reinicio
python tests/test_qgis_fuego.py <tmp>        # PyQGIS: punto de ignición y frente animable
python tests/test_multiamenaza.py  # sin red, niveles, índice y ranking
python tests/test_respuesta.py     # sin red, tiempos desde bomberos/salud/policía
python tests/test_qgis_resumen.py <tmp>      # PyQGIS: multiamenaza y respuesta
python tests/test_qgis_menu.py <tmp>         # PyQGIS: submenús, iconos y grupos de Processing
python tests/test_qgis.py <tmp> <exposicion.gpkg>   # dentro de PyQGIS
```

## Estructura
```
riesgogis/
  core/            núcleo independiente de QGIS
    modelo.py        Capa, Metadato, Parametro, Resultado (el estándar)
    grilla.py        grilla común, lectura/reproyección GDAL, escritura GeoTIFF
    hidrologia.py    Priority-Flood, D8, acumulación, HAND, tramos
    adaptadores/     remotos (Copernicus, Sentinel-2), gem15 (Google, 15 m), osm, edificios (Microsoft),
                     arcgis (genérico, SHOA, SERNAGEOMIN, CONAF), locales
    meteo.py         malla Open-Meteo, interpolación horaria, regla 30-30-30, intensidad 15 min
    motores/         aluvion_postincendio, inundacion_hand, tsunami_cota, incendio_interfaz,
                     pronostico (condiciones_72h, aluvion_pronostico),
                     observacion (inundacion_observada), evacuacion (evacuacion_tsunami),
                     propagacion (propagacion_incendio), multiamenaza (multiamenaza_manzanas),
                     respuesta (respuesta_emergencia)
    fuego.py         modelo Kitral: combustibles CONAF→Kitral, velocidad, elipse, propagación
    focos.py         focos de calor FIRMS: lectura, área observada, validación por pasada
    poblacion.py     población del Censo 2024 por zona de amenaza
    evacuacion.py    red peatonal, rutas, simulación con congestión y colas
    laboratorio.py   recorte de la simulación como escenario del Laboratorio Peatonal
    salidas.py       GeoTIFF+QML, GeoPackage, tablas rg_*, exposición
    pipeline.py      punto de entrada único
  qgis_proc/       proveedor y algoritmo genérico de Processing
  plugin.py        menú y barra de herramientas
  interfaz.py      módulos del menú, etiquetas e iconos (icons/*.svg)
  cli.py           línea de comandos
```
