# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Adaptadores de fuentes: convierten una fuente externa al modelo común (Capa).

Para sumar una fuente nueva basta con escribir una función
    @adaptador("mi_fuente", tipo="raster", titulo="...")
    def mi_fuente(ctx, nombre, insumo, **opciones) -> Capa
y elegirla en `fuentes={"insumo": {"adaptador": "mi_fuente", ...}}`.
"""
import os

ADAPTADORES = {}


def adaptador(ident, tipo, titulo, remoto=False):
    def deco(fn):
        fn.ident, fn.tipo, fn.titulo, fn.remoto = ident, tipo, titulo, remoto
        ADAPTADORES[ident] = fn
        return fn
    return deco


_EXT_RASTER = (".tif", ".tiff", ".vrt", ".img", ".asc", ".hgt", ".jp2", ".nc")


def resolver(ctx, nombre, spec, insumo):
    """spec puede ser: id de adaptador ('copernicus_dem'), ruta a archivo, o
    dict {'adaptador': id, ...opciones}."""
    opciones = {**insumo.opciones_defecto, **insumo.opciones_fijas} if insumo else {}
    if isinstance(spec, dict):
        spec = dict(spec)
        ident = spec.pop("adaptador", None)
        opciones.update(spec)
        if ident is None and "ruta" in spec:
            ident = "raster_local" if spec["ruta"].lower().endswith(_EXT_RASTER) else "vector_local"
    elif isinstance(spec, str) and spec in ADAPTADORES:
        ident = spec
    elif isinstance(spec, str) and (os.path.exists(spec.split("|")[0]) or "://" in spec):
        ruta = spec
        ident = "raster_local" if ruta.lower().split("|")[0].endswith(_EXT_RASTER) else "vector_local"
        opciones["ruta"] = ruta
    else:
        raise ValueError(f"Fuente desconocida para '{nombre}': {spec!r}")
    if ident not in ADAPTADORES:
        raise ValueError(f"Adaptador '{ident}' no existe. Disponibles: {sorted(ADAPTADORES)}")
    fn = ADAPTADORES[ident]
    ctx.log(f"Insumo '{nombre}' <- {fn.titulo}")
    return fn(ctx, nombre, insumo, **opciones)


# registra los adaptadores incluidos
from . import locales, remotos, osm, edificios, arcgis, meteorologia, radar, gem15  # noqa: E402,F401
