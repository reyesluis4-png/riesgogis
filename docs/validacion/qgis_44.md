# Validación contra QGIS 4.4

Ejecución de la integración continua **Pruebas #4** (commit `33602b2`, 10 de diciembre de 2026) en la imagen
`qgis/qgis:stable`, **QGIS 4.4.0 «Auckland»**. Resultado: 70 pruebas aprobadas y 1 omitida (el estilo de
respaldo para QGIS < 4.4, que no aplica). Los archivos JSON originales están en [qgis44/](qgis44/).

## Hidrología D8: RiesgoGIS frente a los algoritmos nativos de QGIS

RiesgoGIS calcula su hidrología con numpy para funcionar desde QGIS 3.22. Se compara celda a celda con los
algoritmos que QGIS incorpora en la versión 4.4, sobre un valle sintético de 70×80 celdas de 30 m.

| Prueba | Algoritmo de QGIS | Celdas comparadas | Celdas distintas |
|---|---|---|---|
| Dirección de flujo D8 | `native:flowdirection` | 5.304 (todas las interiores) | **0** |
| Cuenca aportante a un punto | `native:upslopeareafromlayer` (método D8) | 2.754 en la cuenca de QGIS; 2.754 en la de RiesgoGIS | **0** |

Se excluye el borde de la grilla porque QGIS no asigna dirección a esas celdas.

## Dirección de avance del fuego dibujada con flechas

La capa «Dirección de avance del fuego» (componentes este y norte, y velocidad del frente) se dibuja con la
representación de campo vectorial que trae QGIS 4.4 (`QgsRasterVectorFieldRenderer`, tipo `vectorfield`,
bandas 1 y 2). Incendio sintético en combustible homogéneo con viento de 20 km/h del suroeste.

- Rumbo medio del avance: **45,0°** (esperado: 45°, hacia el noreste).
- Imagen generada por QGIS durante la prueba:

![Flechas de avance del fuego dibujadas por QGIS 4.4](qgis44_avance_fuego_flechas.png)

La exactitud de la dirección se valida aparte contra la solución exacta del modelo:
[avance_fuego.md](avance_fuego.md) (error mediano de 1,5–2,3°).
