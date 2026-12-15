# Cómo colaborar con RiesgoGIS

¡Gracias por su interés! RiesgoGIS crece con aportes de personas que trabajan en gestión del riesgo,
SIG, hidrología, incendios, programación y docencia. No hace falta programar para colaborar.

## Formas de aportar

| Aporte | Cómo |
|---|---|
| Reportar un error | Issue con la plantilla *Error*. Adjunte el `reporte.md` de la ejecución (trae parámetros y fuentes). |
| **Caso de validación** | Issue con la plantilla *Caso de validación*: un evento real con datos observados (perímetro de incendio, mancha de inundación, tiempos de evacuación). Es el aporte más valioso. |
| Nueva fuente de datos | Issue con la plantilla *Fuente de datos*. Indique URL, licencia, cobertura y formato. |
| Mejora de un modelo | Abra primero un issue para discutir el método y su validación, y después un pull request. |
| Documentación, traducción, ejemplos | Pull request directo. |
| Revisión técnica | Comente en los issues con la etiqueta `revisión técnica`. |

## Preparar el entorno

RiesgoGIS no tiene dependencias fuera de QGIS: usa GDAL, numpy y, en `qgis_proc`, PyQGIS.

```bash
git clone https://github.com/reyesluis4-png/riesgogis.git
cd riesgogis
python3 -m pip install pytest          # en el Python que trae QGIS (OSGeo4W Shell en Windows)
python3 -m pytest -q                   # todo: núcleo y QGIS
python3 -m pytest -q --ignore=tests/qgis   # solo el núcleo (basta con GDAL y numpy)
```

Para probar el complemento en QGIS, enlace la carpeta `riesgogis/` dentro de la carpeta de complementos
de su perfil, o arme el zip con `python3 scripts/empaquetar.py` e instálelo desde *Instalar a partir de ZIP*.

## Cómo está organizado

```
riesgogis/
  core/                 núcleo SIN QGIS (GDAL + numpy): se puede usar desde la línea de comandos
    motores/            una orden = un motor (@registrar), con insumos, parámetros y reporte
    adaptadores/        cómo se obtiene cada insumo (@adaptador): archivos locales, Copernicus, OSM…
    contexto.py         área, grilla, insumos, avisos y trazabilidad de una ejecución
    salidas.py          GeoTIFF + GeoPackage + reporte.md + tablas rg_capas / rg_ejecuciones
  qgis_proc/            algoritmos de Processing generados a partir de los motores
  interfaz.py           menú: módulos, etiquetas e iconos
  ESTANDAR.md           estándar de datos (nombres, categorías, metadatos obligatorios)
tests/                  pytest; tests/qgis requiere PyQGIS
scripts/empaquetar.py   arma el zip instalable
```

Un motor **no sabe de QGIS**: recibe un `Contexto`, pide insumos por nombre (`ctx.obtener("dem")`) y
escribe resultados con `salida.raster(...)` / `salida.vector(...)`. La interfaz de QGIS se genera sola a
partir de sus `insumos` y `parametros`.

### Agregar una orden (motor)

1. Cree `riesgogis/core/motores/<nombre>.py` con una clase decorada con `@registrar` (copie la estructura
   de un motor parecido) e impórtela en `core/motores/__init__.py`.
2. Agréguela a `MODULOS` en `riesgogis/interfaz.py`, con su icono SVG de 24×24 en `riesgogis/icons/`.
3. Escriba su prueba en `tests/` con datos sintéticos (`tests/sinteticos.py`) y súmela a `CUBIERTOS` en
   `tests/test_nucleo.py`. `test_todos_los_motores_tienen_prueba` falla si la olvida.
4. El reporte debe decir qué supone el método y dónde falla, y citar sus fuentes.

### Agregar un adaptador (fuente de datos)

1. Función decorada con `@adaptador("id", "raster"|"vector", "Título", remoto=True|False)` en
   `core/adaptadores/`. Debe devolver una `Capa` con `Metadato` completo: fuente, URL, fecha del dato,
   resolución y **licencia**.
2. Si la fuente puede fallar, debe fallar con un mensaje claro o con un aviso (`ctx.aviso`), nunca en
   silencio.
3. Pruébela sin red: simule la respuesta del servicio con archivos locales o un servidor HTTP local (ver
   `tests/test_gem15.py` y `tests/test_adaptadores.py`).

## Regla de oro

Todo resultado de RiesgoGIS debe poder justificarse ante terceros. Antes de proponer una fuente o una
herramienta nueva, lea [docs/PRINCIPIOS.md](docs/PRINCIPIOS.md): cada fuente declara fuente, fecha,
licencia y confianza; cada herramienta declara su naturaleza y sus referencias; y los reportes
describen sin calificar a terceros. `tests/test_trazabilidad.py` lo verifica.

## Reglas para las pruebas

- **Sin internet.** Use datos sintéticos o servidores locales. La integración continua corre sin red.
- **Rápidas.** La batería completa toma menos de un minuto. Marque con `@pytest.mark.lento` lo que
  tarde más de 30 s.
- **Prueban el comportamiento,** no la implementación: «la franja de agua detiene el fuego», «la central
  de alarmas no cuenta como cuartel».
- **Errores corregidos:** todo error que se corrige trae una prueba que lo habría detectado.

## Estilo

- **Código y comentarios en español,** como el resto del proyecto. Los nombres técnicos estándar
  (`dem`, `dnbr`, `hand`) se mantienen.
- **Formato:** líneas de hasta 120 caracteres; la integración continua revisa errores con `ruff`.
- **Encabezado de licencia** en cada archivo `.py`:
  `# SPDX-License-Identifier: GPL-3.0-or-later` (lo verifica `tests/test_proyecto.py`).
- **Compatibilidad:** debe funcionar en QGIS 3.22 a 4.x (Qt5 y Qt6). Para enumeraciones de Qt, siga el
  patrón de `herramientas/acerca.py`.

## Pull requests

1. Haga un fork, cree una rama (`git switch -c mejora/descripcion-corta`) y haga commits pequeños.
2. **Firma DCO:** use `git commit -s`. Con eso declara que tiene derecho a aportar ese código bajo la
   licencia del proyecto ([Developer Certificate of Origin](https://developercertificate.org/)).
3. `python3 -m pytest -q` debe pasar. Si cambia el comportamiento visible, agregue una línea a
   `CHANGELOG.md` en la sección «Sin publicar».
4. Complete la plantilla del pull request. Si el cambio afecta resultados, incluya una comparación
   antes/después en un caso real.

## Datos y licencias

- **Código:** al aportar, acepta que se distribuya bajo **GPL-3.0-or-later**.
- **Datos ajenos:** no suba al repositorio datos con licencia que no permita redistribuirlos. Las pruebas
  usan datos sintéticos y los casos reales se describen con un enlace a la fuente.
- **Datos personales:** no suba datos personales. La información del Censo se usa agregada por manzana,
  como la publica el INE.

## Dudas

Abra un issue con la etiqueta `pregunta`. Las decisiones de diseño se discuten en issues abiertos, para
que quede registro.
