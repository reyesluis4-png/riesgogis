# Evidencias de validación

Toda la evidencia de este directorio se puede reproducir con los scripts del repositorio, sin internet.

| Qué se valida | Cómo | Resultado |
|---|---|---|
| Dirección y velocidad de avance del fuego | Contra la solución exacta del modelo en combustible y terreno homogéneos (`scripts/validar_avance_fuego.py`) | [avance_fuego.md](avance_fuego.md) |
| Hidrología D8 de RiesgoGIS (dirección de flujo y cuenca aportante) | Contra los algoritmos nativos de QGIS 4.4 `native:flowdirection` y `native:upslopeareafromlayer` (`tests/qgis/test_qgis_hidrologia.py`) | [qgis_44.md](qgis_44.md): 0 celdas distintas en ambas pruebas (QGIS 4.4.0) |
| Dibujo de las flechas con `QgsRasterVectorFieldRenderer` | Render de la capa `avance_fuego` en QGIS 4.4 (`tests/qgis/test_qgis_campo_vectorial.py`) | [qgis_44.md](qgis_44.md): flechas dibujadas, rumbo medio 45,0° |

## Evidencias de la integración continua

Cada ejecución de **Actions → Pruebas** guarda, por versión de QGIS, un artefacto `evidencia-qgis-N` con:

- `resultados_pytest.xml` y `salida_pytest.txt`: el resultado de cada prueba;
- `hidrologia_direccion_d8.json` y `hidrologia_cuenca_aportante.json`: celdas comparadas y celdas distintas;
- `avance_fuego_flechas.png` y `.json`: la capa de avance dibujada con flechas por QGIS.

La página de la ejecución muestra además una tabla resumen con esos números.

Las validaciones contra incendios reales (focos FIRMS: Viña del Mar 2024, Santa Juana 2023) y contra la
inundación observada con radar (Licantén 2023) se describen en el README del complemento.
