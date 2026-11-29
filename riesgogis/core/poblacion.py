# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Población expuesta por manzana (Censo 2024 del INE u otra capa de polígonos con
población), común a todas las órdenes.

Cada manzana aporta a una zona la fracción de su superficie que cae en ella
(supuesto: la población se reparte de forma pareja dentro de la manzana)."""
import numpy as np
from osgeo import gdal, ogr, osr

# nombres de campo reconocidos (minúsculas); el primero que exista se usa
CAMPOS = {
    "personas": ("n_per", "total_personas", "personas", "n_personas", "pers", "poblacion", "total_pers"),
    "mayores_60": ("n_edad_60_mas", "edad_60_mas", "n_60_mas", "mayores_60"),
    "viviendas": ("n_vp", "n_viviendas", "total_viviendas", "viviendas", "n_vivienda"),
    "dificultad_mover": ("n_dificultad_mover", "dificultad_mover"),
}
CODIGO = ("cod_manzana", "manzent", "id_manzana", "manzana", "cod_mz")
NOMBRES = {"personas": "Personas", "mayores_60": "Mayores de 60", "viviendas": "Viviendas",
           "dificultad_mover": "Con dificultad para moverse"}


def _srs(epsg):
    s = osr.SpatialReference()
    s.ImportFromEPSG(int(epsg))
    s.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return s


def _mem_vector():
    drv = ogr.GetDriverByName("MEM")
    if drv is None or not drv.GetMetadataItem("DCAP_VECTOR"):
        drv = ogr.GetDriverByName("Memory")
    return drv.CreateDataSource("")


def campos_reconocidos(nombres, campo_poblacion=None):
    low = {n.lower(): n for n in nombres}
    out = {}
    for clave, opciones in CAMPOS.items():
        if clave == "personas" and campo_poblacion:
            opciones = (campo_poblacion.lower(),) + opciones
        for o in opciones:
            if o in low:
                out[clave] = low[o]
                break
    return out


def manzanas_en_grilla(capa, g, campo_poblacion=None, extra=()):
    """Lee las manzanas que tocan la grilla. Devuelve (registros, índice raster)
    registros: dict(cod, pob, geom en el SRC de la grilla, + campos reconocidos);
    índice: raster int con el número de registro de cada celda (-1 sin manzana)."""
    ds = ogr.Open(capa.ruta)
    if ds is None:
        raise ValueError(f"No se pudo abrir {capa.ruta}")
    lyr = ds.GetLayerByName(capa.capa) if capa.capa else ds.GetLayer(0)
    defn = lyr.GetLayerDefn()
    nombres = [defn.GetFieldDefn(i).GetName() for i in range(defn.GetFieldCount())]
    campos = campos_reconocidos(nombres, campo_poblacion)
    if "personas" not in campos:
        raise ValueError(f"La capa de manzanas no tiene un campo de población reconocido "
                         f"({', '.join(CAMPOS['personas'])}). Campos: {', '.join(nombres[:25])}")
    low = {n.lower(): n for n in nombres}
    cod_campo = next((low[c] for c in CODIGO if c in low), None)
    src = lyr.GetSpatialRef()
    if src is None:
        src = _srs(4326)
    src = src.Clone()
    src.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    ct = osr.CoordinateTransformation(src, _srs(g.epsg))
    mem = _mem_vector()
    ml = mem.CreateLayer("m", _srs(g.epsg), ogr.wkbMultiPolygon)
    ml.CreateField(ogr.FieldDefn("rid", ogr.OFTInteger))
    x1, y0 = g.x0 + g.ancho * g.res, g.y1 - g.alto * g.res
    regs = []
    for f in lyr:
        geo = f.GetGeometryRef()
        if geo is None:
            continue
        geo = geo.Clone()
        geo.Transform(ct)
        mn, mx, my0, my1 = geo.GetEnvelope()
        if mx < g.x0 or mn > x1 or my1 < y0 or my0 > g.y1:
            continue
        r = dict(cod=str(f.GetField(cod_campo) if cod_campo else f.GetFID()), geom=geo)
        for clave, campo in campos.items():
            v = f.GetField(campo)
            r[clave] = float(v) if v is not None else 0.0
        r["pob"] = r["personas"]
        for c in extra:
            if c.lower() in low:
                r[c] = f.GetField(low[c.lower()])
        regs.append(r)
        nf = ogr.Feature(ml.GetLayerDefn())
        nf.SetField("rid", len(regs))
        nf.SetGeometry(geo)
        ml.CreateFeature(nf)
    rd = gdal.GetDriverByName("MEM").Create("", g.ancho, g.alto, 1, gdal.GDT_Int32)
    rd.SetGeoTransform(g.geotransform)
    rd.SetProjection(g.wkt)
    gdal.RasterizeLayer(rd, [1], ml, options=["ATTRIBUTE=rid"])
    idx = rd.GetRasterBand(1).ReadAsArray() - 1
    return regs, idx, campos


def fracciones(regs, idx, mascara, g):
    """Fracción de cada manzana dentro de la máscara (las menores que una celda usan su centroide)."""
    n = len(regs)
    tot = np.bincount(idx[idx >= 0], minlength=n)
    den = np.bincount(idx[(idx >= 0) & mascara], minlength=n)
    fr = np.where(tot > 0, den / np.maximum(tot, 1), 0.0)
    for k in np.nonzero(tot == 0)[0]:
        c = regs[k]["geom"].Centroid()
        r, col = g.fila_col(c.GetX(), c.GetY())
        if 0 <= r < g.alto and 0 <= col < g.ancho:
            fr[k] = float(mascara[r, col])
    return fr


def evaluar_poblacion(ctx, salida, zonas, etiquetas=None, nombre_capa="poblacion_expuesta"):
    """Personas, mayores de 60, viviendas y personas con dificultad para moverse en cada zona
    (dict nombre -> máscara booleana). Requiere el insumo opcional 'poblacion'. Guarda el
    resumen en ctx.cache['poblacion_expuesta'] para el reporte y devuelve ese resumen."""
    if "poblacion" not in ctx.insumos_motor:
        return None
    cap = ctx.obtener_opcional("poblacion")
    if cap is None:
        return None
    g = ctx.grilla
    try:
        regs, idx, campos = manzanas_en_grilla(cap, g, ctx.params.get("campo_poblacion"))
    except ValueError as e:
        ctx.aviso(str(e))
        return None
    if not regs:
        ctx.aviso("La capa de población no tiene manzanas dentro del área.")
        return None
    claves = [c for c in CAMPOS if c in campos]
    resumen, fr = {}, {}
    for z, m in zonas.items():
        fr[z] = fracciones(regs, idx, np.asarray(m, bool), g)
        d = {c: int(round(sum(r[c] * f for r, f in zip(regs, fr[z])))) for c in claves}
        d["manzanas"] = int((fr[z] > 0).sum())
        resumen[z] = d
    total = {c: int(round(sum(r[c] for r in regs if idx is not None))) for c in claves}
    registros = []
    for k, r in enumerate(regs):
        if not any(fr[z][k] > 0 for z in zonas):
            continue
        rec = dict(cod_manzana=r["cod"], **{c: r[c] for c in claves})
        for z in zonas:
            rec[f"frac_{z}"] = round(float(fr[z][k]), 3)
            rec[f"pers_{z}"] = round(float(r["personas"] * fr[z][k]), 1)
        rec["geometria"] = r["geom"]
        registros.append(rec)
    if registros:
        salida.vector(nombre_capa, registros, "Población expuesta por manzana", ogr.wkbMultiPolygon,
                      categoria="exposicion",
                      descripcion="Fracción de cada manzana dentro de cada zona y personas equivalentes")
    info = dict(zonas=resumen, en_area=total, etiquetas=etiquetas or {}, fuente=cap.meta.titulo,
                campos=campos)
    ctx.cache["poblacion_expuesta"] = info
    ctx.log("Población expuesta: " + "; ".join(
        f"{(etiquetas or {}).get(z, z)} {d.get('personas', 0)} personas" for z, d in resumen.items()))
    return info


def tabla_md(info):
    """Sección de reporte con la población expuesta."""
    if not info:
        return ""
    claves = [c for c in CAMPOS if c in info["campos"]]
    L = ["## Población expuesta (Censo)", "",
         f"Fuente: {info['fuente']}. Cada manzana aporta la fracción de su superficie dentro de la zona "
         "(se supone población repartida de forma pareja en la manzana).", "",
         "| Zona | Manzanas | " + " | ".join(NOMBRES[c] for c in claves) + " |",
         "|---|---|" + "---|" * len(claves)]
    for z, d in info["zonas"].items():
        L.append(f"| {info['etiquetas'].get(z, z)} | {d['manzanas']} | " +
                 " | ".join(f"{d.get(c, 0):,}".replace(",", ".") for c in claves) + " |")
    L.append(f"| *Total en el área analizada* | | " +
             " | ".join(f"{info['en_area'].get(c, 0):,}".replace(",", ".") for c in claves) + " |")
    return "\n".join(L) + "\n"


def insumo():
    """Insumo opcional estándar de población para cualquier motor."""
    from .contexto import Insumo
    return Insumo("poblacion", "Población por manzana (Censo 2024, INE)", "exposicion", "vector", None,
                  requerido=False,
                  ayuda="Opcional. Capa de manzanas con población (n_per en el Censo 2024). "
                        "Si se indica, el reporte suma personas, mayores de 60 y viviendas expuestas.")
