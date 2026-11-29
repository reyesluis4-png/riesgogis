# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Fuentes locales: cualquier raster o vector que lea GDAL/OGR (GeoTIFF, LiDAR
remuestreado, GPKG, SHP, GeoJSON, capas exportadas desde QGIS...)."""
import os

import numpy as np

from . import adaptador
from ..grilla import leer_en_grilla
from ..modelo import Capa, Metadato


def _meta(nombre, insumo, tipo, ruta, opciones, fuente_def):
    return Metadato(
        nombre=nombre,
        categoria=opciones.get("categoria") or (insumo.categoria if insumo else "base"),
        tipo=tipo,
        titulo=opciones.get("titulo") or (insumo.titulo if insumo else nombre),
        fuente=opciones.get("fuente") or fuente_def,
        url=ruta,
        fecha_dato=opciones.get("fecha_dato", ""),
        resolucion_m=opciones.get("resolucion_m"),
        unidad=opciones.get("unidad", ""),
        licencia=opciones.get("licencia", ""),
        confianza=opciones.get("confianza", "media"),
        oficial=bool(opciones.get("oficial", False)),
        descripcion=opciones.get("descripcion", ""),
    )


@adaptador("raster_local", "raster", "Raster local (GeoTIFF u otro formato GDAL)")
def raster_local(ctx, nombre, insumo, ruta, remuestreo="bilinear", banda=1,
                 nodata=None, escala=1.0, desplazamiento=0.0, **opciones):
    if not (os.path.exists(ruta) or "://" in ruta):
        raise FileNotFoundError(ruta)
    arr = leer_en_grilla(ruta, ctx.grilla, remuestreo, nodata, escala, desplazamiento, banda)
    if not np.isfinite(arr).any():
        raise ValueError(f"El raster {ruta} no cubre el área de estudio")
    meta = _meta(nombre, insumo, "raster", ruta, opciones, "Archivo del usuario")
    return Capa(meta, datos=arr)


@adaptador("vector_local", "vector", "Vector local (GPKG, SHP, GeoJSON u otro formato OGR)")
def vector_local(ctx, nombre, insumo, ruta, capa=None, **opciones):
    from osgeo import ogr
    base = ruta
    if "|layername=" in ruta:                       # formato de fuente de QGIS
        base, capa = ruta.split("|layername=")[0], ruta.split("|layername=")[1].split("|")[0]
    if not os.path.exists(base):
        raise FileNotFoundError(base)
    ds = ogr.Open(base)
    if ds is None:
        raise ValueError(f"OGR no pudo abrir {base}")
    lyr = ds.GetLayerByName(capa) if capa else ds.GetLayer(0)
    if lyr is None:
        raise ValueError(f"No existe la capa '{capa}' en {base}")
    meta = _meta(nombre, insumo, "vector", base, opciones, "Archivo del usuario")
    return Capa(meta, ruta=base, capa=lyr.GetName())
