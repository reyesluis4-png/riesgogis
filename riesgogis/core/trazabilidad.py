# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Regla de oro de RiesgoGIS: todo resultado debe poder justificarse.

Cada ejecución deja, junto a sus resultados:
- en el reporte: método y referencias, alcance y uso, y datos de reproducibilidad;
- en `trazabilidad.json`: versión de RiesgoGIS y del entorno, parámetros, fuentes y la
  huella SHA-256 de cada archivo de entrada y de salida, para demostrar con qué datos se
  obtuvo un resultado y que este no fue alterado después.
Ver docs/PRINCIPIOS.md."""
import hashlib
import json
import os
import platform

NATURALEZAS = {
    "modelo": "Modelo de susceptibilidad o de escenario: estima dónde una amenaza es más o menos "
              "probable o intensa con un método simplificado. No es una observación ni una predicción.",
    "simulacion": "Simulación de escenario: reproduce un evento hipotético con supuestos explícitos "
                  "(ignición, meteorología, comportamiento). Otro escenario da otro resultado.",
    "observacion": "Observación remota: detección a partir de imágenes satelitales en una fecha dada, "
                   "con errores de omisión y comisión propios del sensor y del método.",
    "indice": "Índice indicativo: combina factores con ponderaciones declaradas; ordena zonas de "
              "mayor a menor, no mide una probabilidad.",
    "agregacion": "Agregación: resume resultados de otras herramientas o de fuentes oficiales; hereda "
                  "sus supuestos y limitaciones.",
}

ALCANCE = (
    "Este resultado es **indicativo** y sirve para priorizar y orientar estudios. No es un estudio "
    "fundado de riesgo (OGUC art. 2.1.17), no reemplaza la cartografía oficial (SHOA, SERNAGEOMIN, "
    "SENAPRED, DOH, instrumentos de planificación) y **no califica la seguridad, el diseño, la "
    "operación ni el cumplimiento normativo de ninguna instalación, empresa o institución**. Que un "
    "elemento aparezca dentro de una zona modelada significa solo eso: que el método descrito, con los "
    "datos indicados y en la fecha indicada, lo ubica allí. Los datos de terceros se reproducen como "
    "fueron publicados por su fuente, con su fecha. Toda cifra puede rastrearse con las tablas "
    "`rg_capas` y `rg_ejecuciones` y con `trazabilidad.json`.")


def sha256(ruta, bloque=1 << 20):
    """Huella SHA-256 de un archivo (None si no es un archivo legible)."""
    ruta = (ruta or "").split("|")[0]
    if not ruta or not os.path.isfile(ruta):
        return None
    h = hashlib.sha256()
    with open(ruta, "rb") as f:
        for trozo in iter(lambda: f.read(bloque), b""):
            h.update(trozo)
    return h.hexdigest()


def version_riesgogis():
    md = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "metadata.txt")
    try:
        with open(md, encoding="utf-8") as f:
            for linea in f:
                if linea.startswith("version="):
                    return linea.split("=", 1)[1].strip()
    except OSError:
        pass
    return "desconocida"


def entorno():
    from osgeo import gdal
    import numpy
    d = dict(riesgogis=version_riesgogis(), python=platform.python_version(),
             gdal=gdal.__version__, numpy=numpy.__version__, sistema=platform.platform(terse=True))
    try:
        from qgis.core import Qgis
        d["qgis"] = Qgis.version()
    except Exception:
        d["qgis"] = "sin QGIS (línea de comandos)"
    return d


def seccion_reporte(motor, ent):
    L = ["## Método y referencias", "",
         f"- **Tipo de resultado:** {NATURALEZAS.get(motor.naturaleza, motor.naturaleza)}"]
    if motor.referencias:
        L.append("- **Base metodológica:**")
        L += [f"  - {r}" for r in motor.referencias]
    L += ["", "## Alcance y uso de este resultado", "", ALCANCE, "",
          "## Reproducibilidad", "",
          f"RiesgoGIS {ent['riesgogis']} · QGIS {ent['qgis']} · GDAL {ent['gdal']} · "
          f"Python {ent['python']}. Huellas SHA-256 de entradas y salidas en `trazabilidad.json`."]
    return "\n".join(L)


def escribir(carpeta, motor, aoi, params, fuentes, entradas, salidas, ent, fecha):
    """`entradas` y `salidas`: listas de (nombre, metadato_dict, ruta)."""
    def filas(lista):
        out = []
        for nombre, meta, ruta in lista:
            # archivo usado: el de la capa o, si se leyó directo de un archivo local, el original
            archivo = (ruta or "").split("|")[0]
            if not os.path.isfile(archivo):
                archivo = str(meta.get("url") or "").split("|")[0]
            if not os.path.isfile(archivo):
                archivo = ""
            dentro = archivo and os.path.abspath(archivo).startswith(os.path.abspath(carpeta))
            out.append(dict(nombre=nombre, fuente=meta.get("fuente"), url=meta.get("url"),
                            fecha_dato=meta.get("fecha_dato"), fecha_acceso=meta.get("fecha_acceso"),
                            licencia=meta.get("licencia"), confianza=meta.get("confianza"),
                            oficial=meta.get("oficial"),
                            archivo=(os.path.relpath(archivo, carpeta) if dentro else archivo) or None,
                            sha256=sha256(archivo)))
        return out
    doc = dict(regla="Todo resultado de RiesgoGIS debe poder justificarse (docs/PRINCIPIOS.md)",
               fecha_ejecucion=fecha, motor=motor.id, titulo=motor.titulo,
               naturaleza=motor.naturaleza, referencias=list(motor.referencias),
               entorno=ent, aoi_wgs84=aoi, parametros=params,
               fuentes={k: (v if isinstance(v, (str, dict)) else str(v)) for k, v in fuentes.items()},
               entradas=filas(entradas), salidas=filas(salidas), alcance=ALCANCE)
    ruta = os.path.join(carpeta, "trazabilidad.json")
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2, default=str)
    return ruta
