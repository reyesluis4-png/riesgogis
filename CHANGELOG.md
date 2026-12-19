# Registro de cambios

Formato: una sección por versión, la más reciente arriba. Mantenga en sincronía con
`changelog` de `riesgogis/metadata.txt` (lo verifica `tests/test_proyecto.py`).

## Sin publicar

- Nuevas fuentes oficiales de SENAPRED (Visor Chile Preparado, servicios ArcGIS públicos 2024): área de
  evacuación y puntos de encuentro por tsunami, peligro volcánico, volcanes activos y recurrencia de
  incendios forestales. Se registran como oficiales, con confianza media y la salvedad de SENAPRED de que
  su despliegue es referencial. Servicios identificados gracias al proyecto chile-3d de Ian Arias (GeoIAN).
- Nueva orden «Información oficial SENAPRED por elemento expuesto»: para cada colegio, centro de salud u
  otro punto, reproduce sin modelar la información oficial (evacuación por tsunami, distancia en línea recta
  al punto de encuentro, peligro volcánico, volcán más cercano, recurrencia de incendios). Si un servicio no
  responde, sigue y avisa que la falta de datos no significa falta de amenaza. Probada contra los servicios
  reales en Viña del Mar (181 elementos, 50 s). El reporte informa el estado de cada capa consultada y separa
  «SENAPRED no registra zonas aquí» de «el servicio no respondió»; ninguna celda queda vacía. Los puntos de
  encuentro se identifican por su código SENAPRED (campo `name`), porque `nombre_pe` viene vacío.
- **Regla de oro: todo resultado debe poder justificarse** (docs/PRINCIPIOS.md). Cada ejecución escribe
  `trazabilidad.json` con versión y entorno, parámetros, fuentes, fecha de acceso a cada dato y huella
  SHA-256 de entradas y salidas. Los reportes suman las secciones «Método y referencias», «Alcance y uso
  de este resultado» y «Reproducibilidad». Cada herramienta declara su naturaleza (modelo, simulación,
  observación, índice o agregación) y su base bibliográfica. Pruebas automáticas verifican que las
  fuentes declaren fecha y licencia y que los reportes describan sin calificar a terceros.
- Nueva orden «Cuencas aportantes a puntos críticos» (Aluviones e inundaciones): delimita lo que drena hacia
  cada colegio, centro de salud, cuartel o punto que indique el usuario, con ajuste al cauce cercano, área,
  desnivel, índice de Melton, pendiente media y fracción quemada (con dNBR). Por defecto usa el equipamiento
  crítico de OpenStreetMap (nueva fuente `osm_equipamiento`). Funciona desde QGIS 3.22.
- La hidrología D8 de RiesgoGIS se compara en las pruebas con los algoritmos nativos de QGIS 4.4
  (`native:flowdirection` y `native:upslopeareafromlayer`): mismas direcciones y misma cuenca aportante.
  Integración continua ampliada a QGIS 4.4.
- Propagación de incendio: nueva capa «Dirección de avance del fuego» (este, norte y velocidad del frente,
  calculadas del gradiente de la hora de llegada). En QGIS 4.4 o superior se dibuja con flechas
  (QgsRasterVectorFieldRenderer); en versiones anteriores, como velocidad. Validada contra la solución
  exacta del modelo: error de dirección mediano de 1,5–2,3° (docs/validacion/avance_fuego.md).
- La integración continua guarda evidencias por versión de QGIS (resultados, comparaciones hidrológicas e
  imagen de las flechas) y muestra una tabla resumen en cada ejecución.
- Proyecto publicado como software libre bajo GPL-3.0-or-later: licencia, encabezados SPDX, aviso de terceros
  (NOTICE.md), guía de colaboración, código de conducta, hoja de ruta y plantillas de GitHub.
- Batería de pruebas con pytest (61 pruebas, sin red, datos sintéticos) e integración continua con QGIS 3.34
  y la última versión.
- Corregido: al recargar el complemento con el proveedor de Processing ya registrado, QGIS rechazaba el
  duplicado y desactivar el complemento producía un error.

## 0.7.0

Propagación de incendio: conjunto opcional de 10 simulaciones (dirección del viento ±15°/±30°, velocidad ×1/×1,5) con probabilidad de quema, llegada más temprana plausible, población en zona probable y de alerta, y validación del conjunto contra focos FIRMS. Ajuste de viento al relieve (MicroMet) en el núcleo, sin mejora medible en los casos de validación.

## 0.6.4

Nueva fuente de elevación GEM-15 (Google Research, 15 m, CC-BY 4.0, experimental): terreno desnudo (gem15_dtm) o superficie (gem15_dsm), elegible en cada orden con DEM; huecos rellenos con Copernicus. Los reportes incluyen la licencia de cada insumo.

## 0.6.3

Diálogo «Acerca de RiesgoGIS» en el menú, con la lámina descriptiva del complemento; texto «about» actualizado.

## 0.6.2

Interfaz: menú en cuatro módulos (Incendios forestales; Tsunamis; Aluviones e inundaciones; Análisis integrado y respuesta) más utilidades, con un icono SVG por herramienta; los mismos grupos e iconos en la caja de herramientas de Processing; el botón de la barra abre el menú. Corregido: al desactivar o recargar el complemento quedaba el menú «RiesgoGIS» en Complementos.

## 0.6.1

Propagación de incendio: reinicio con focos de calor satelitales (NASA FIRMS, VIIRS 375 m / MODIS 1 km): la simulación parte del área observada a una hora (ya no hace falta el punto de ignición) y se valida pasada a pasada (área total, área nueva, % de focos alcanzados a tiempo y referencia de persistencia). Capas «focos» y «area_observada». Tiempo de respuesta: se excluyen centrales de alarma, cuarteles generales y centros de entrenamiento de bomberos.

## 0.6.0

Población expuesta (Censo 2024: personas, mayores de 60, viviendas, dificultad para moverse) en todas las órdenes con capa de manzanas. Nueva orden «Propagación de incendio con viento» (modelo Kitral, meteorología horaria, frente animable, calibración y validación contra cicatriz dNBR). Nueva orden «Resumen multiamenaza por manzana» (niveles por amenaza, índice, ranking por índice × personas y ficha comunal). Nueva orden «Tiempo de respuesta de emergencia» (minutos en vehículo desde bomberos, salud y policía por manzana; isocronas). Adaptador OSM de servicios de emergencia.

## 0.5.3

Evacuación: los tramos críticos sin nombre ya no se repiten en el reporte.

## 0.5.2

Herramienta «Separar capas de un GeoPackage»: un archivo por capa (o uno con las elegidas), con filtro por atributo y por extensión del mapa; útil para la cartografía del Censo 2024.

## 0.5.1

Escenario para el Laboratorio Peatonal: recorta la vía más congestionada (o la que se indique) con sus accesos y genera un archivo de plano con corredores, escaleras como zonas lentas, fondo a escala y los flujos minuto a minuto que entrega el modelo de ciudad.

## 0.5.0

Evacuación peatonal ante tsunami con animación: población por manzana (Censo 2024), red de calles, veredas y escaleras de OSM con pendiente, congestión (Weidmann/Fruin) con colas y cambio de ruta, demora de reacción, avance ilustrativo del agua desde la carta SHOA; capas animables (personas, agua, congestión), % a salvo por manzana, tramos críticos y flujos por minuto para el Laboratorio Peatonal.

## 0.4.3

Radar: la fecha del evento ya no trae un valor de ejemplo (había que reescribirla tras reiniciar QGIS); el reporte indica el área analizada.

## 0.4.2

Orden de capas corregido (el DEM queda al fondo y no tapa los resultados); nombres de capa legibles.

## 0.4.1

Radar: referencia automática (4 meses antes del evento) si se deja vacía o no tiene pasadas anteriores; mensajes de error explicativos.

## 0.4.0

Observación satelital: inundación observada con radar Sentinel-1 RTC (Planetary Computer, gratuito, de día, de noche y con nubes) por detección de cambios con la misma órbita; umbral automático Otsu acotado; exclusión de agua permanente, pendientes y HAND; validación del modelo HAND; admite imágenes SAR de otros proveedores.

## 0.3.1

Meteorología desde archivo JSON descargado (trabajo sin conexión o con límite diario de Open-Meteo); días en español en los reportes.

## 0.3.0

Pronóstico: módulo meteorológico Open-Meteo (pronóstico hasta 16 días, pronósticos pasados y observado), condiciones de 72 h con regla 30-30-30 y humedad actual de la vegetación (NDMI Sentinel-2), pronóstico de aluvión hora a hora con isoterma 0 °C; capas animables con el Controlador Temporal (se configura solo).

## 0.2.1

Compatible con QGIS 4 (Qt6/PyQt6): qgisMaximumVersion=4.99, QAction desde QtGui, enumeraciones con alcance completo.

## 0.2.0

Fuentes oficiales: SHOA (cartas de inundación por tsunami vía BCN), SERNAGEOMIN (búsqueda automática de mapas de peligro), CONAF (catastro de uso de suelo vía IDE Minagri); adaptador genérico ArcGIS REST; huellas de edificios Microsoft + equipamiento OSM; máscara de lagos y embalses; nuevo motor de incendio en interfaz urbano-forestal con validación contra cicatriz; comparación modelo vs. cartografía oficial; fuentes caídas no detienen el análisis.

## 0.1.0

Primera versión: motores de aluvión post-incendio, inundación HAND y tsunami por cota; adaptadores Copernicus, Sentinel-2, OSM y archivos locales.
