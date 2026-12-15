# Regla de oro de RiesgoGIS: todo resultado debe poder justificarse

RiesgoGIS produce información que puede usarse en decisiones públicas y privadas, y que puede ser
cuestionada por una empresa, una institución o una persona. Por eso, **cada resultado debe poder
justificarse ante terceros**: qué datos se usaron, de quién, de qué fecha, con qué método, con qué
supuestos y con qué límites. Ninguna función se incorpora si no cumple esta regla.

## 1. Lo que cada ejecución deja registrado (automático)

| Dónde | Qué |
|---|---|
| `reporte.md` → *Fuentes y trazabilidad* | Cada insumo con su fuente, fecha del dato, resolución, confianza, si es oficial y licencia |
| `reporte.md` → *Método y referencias* | Tipo de resultado (modelo, simulación, observación, índice o agregación) y su base bibliográfica |
| `reporte.md` → *Alcance y uso* | Texto fijo que delimita qué afirma y qué no afirma el resultado |
| `reporte.md` → *Reproducibilidad* | Versiones de RiesgoGIS, QGIS, GDAL y Python |
| `resultados.gpkg` → `rg_capas`, `rg_ejecuciones` | Metadatos de cada capa, parámetros, fuentes elegidas, avisos, versión y entorno |
| `trazabilidad.json` | Todo lo anterior más la **huella SHA-256** de cada archivo de entrada y de salida, y la fecha en que se obtuvo cada dato |

Con la huella SHA-256 se puede demostrar con qué archivos exactos se obtuvo un resultado y que el
resultado no fue modificado después. Basta recalcularla (`sha256sum archivo` o
`Get-FileHash archivo` en Windows) y compararla con la registrada.

## 2. Reglas de redacción de los resultados

1. **Se describe, no se califica.** Un reporte dice «el depósito X se ubica dentro de la zona de
   susceptibilidad alta de inundación del modelo HAND (DEM Copernicus GLO-30, 2021)». Nunca dice que
   una instalación es *insegura*, que *incumple* una norma, que *colapsará* o que alguien es
   *responsable*. Esas son conclusiones de un estudio técnico o de una autoridad, no de RiesgoGIS.
2. **Se distingue dato, modelo e inferencia.** El dato de un tercero se reproduce como lo publicó su
   fuente y con su fecha (por ejemplo, «volumen autorizado según el catastro SERNAGEOMIN 2026,
   referencial»). El resultado de un modelo se presenta como modelo, con su tipo declarado.
3. **Los datos oficiales prevalecen** sobre los modelos de RiesgoGIS cuando se entregan, y se marcan
   como clase *Oficial*.
4. **Se declaran los supuestos** que no están calibrados localmente (coeficientes de otros países,
   ponderaciones de criterio experto, velocidades supuestas).
5. **Se publican las validaciones**, también las desfavorables (README, *Qué tan bien funciona*, y
   [docs/validacion](validacion/README.md)).
6. **No se rellenan vacíos en silencio.** Si un dato falta (por ejemplo, el volumen de un depósito), el
   resultado lo dice; no se inventa ni se estima sin declararlo.

## 3. Requisitos para incorporar una función nueva

- [ ] Cada fuente nueva (adaptador) declara `fuente`, `url`, `fecha_dato`, `licencia` y `confianza`.
- [ ] Cada herramienta nueva (motor) declara `naturaleza` y `referencias` con su base metodológica.
- [ ] El texto del reporte cumple las reglas de redacción de la sección 2.
- [ ] Hay una prueba automática y, si el método lo permite, una validación publicada en `docs/validacion`.

Las pruebas `tests/test_trazabilidad.py` verifican estos requisitos en cada cambio.

## 4. Alcance legal

RiesgoGIS es una herramienta de *screening* de susceptibilidad, distribuida como software libre
(GPL-3.0-or-later) **sin garantía** (secciones 15 y 16 de la licencia). No es un estudio fundado de
riesgo, no reemplaza la cartografía oficial y no califica la seguridad ni el cumplimiento normativo
de ninguna instalación, empresa o institución. Quien use sus resultados en un informe o una decisión
es responsable de verificarlos con estudios y fuentes competentes.

> Esta página describe prácticas de transparencia del proyecto; no constituye asesoría legal.
