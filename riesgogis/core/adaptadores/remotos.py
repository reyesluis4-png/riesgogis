# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Fuentes abiertas remotas: Copernicus DEM, Sentinel-2 (Earth Search/AWS) y
OpenStreetMap (Overpass)."""
from collections import defaultdict

import numpy as np

from . import adaptador
from ..grilla import leer_en_grilla, mosaico
from ..modelo import Capa, Metadato
from ..red import stac_buscar

EARTH_SEARCH = "https://earth-search.aws.element84.com/v1"


def _href(item, *claves):
    for k in claves:
        if k in item["assets"]:
            return item["assets"][k]
    raise KeyError(f"{item['id']}: sin assets {claves}")


# ------------------------------------------------------------------ DEM
@adaptador("copernicus_dem", "raster", "Copernicus DEM GLO-30 (AWS, 30 m)", remoto=True)
def copernicus_dem(ctx, nombre, insumo, mar_bajo=0.5, **_):
    items = stac_buscar(EARTH_SEARCH, ["cop-dem-glo-30"], ctx.aoi_ll, log=ctx.log)
    if not items:
        raise RuntimeError("No hay teselas Copernicus DEM para el área")
    arrs = []
    for it in items:
        a = _href(it, "data")
        ctx.log(f"  tesela {it['id']}")
        arrs.append(leer_en_grilla(a["href"], ctx.grilla, "bilinear"))
        ctx.verificar_cancelacion()
    dem = mosaico(arrs)
    if mar_bajo is not None:
        dem[dem <= mar_bajo] = np.nan          # mar y cuerpos de agua costeros
    meta = Metadato(nombre=nombre, categoria="base", tipo="raster",
                    titulo="Modelo digital de superficie Copernicus GLO-30",
                    fuente="Copernicus DEM GLO-30 (ESA/Airbus)",
                    url="https://registry.opendata.aws/copernicus-dem/",
                    fecha_dato="2011-2015", resolucion_m=30, unidad="m",
                    licencia="Copernicus DEM licence (uso libre con atribución)",
                    confianza="media",
                    descripcion="DSM: incluye edificios y vegetación; celdas <= %.1f m = mar" % mar_bajo)
    return Capa(meta, datos=dem)


# ------------------------------------------------------------------ Sentinel-2
def _escala(item):
    # Earth Search v1 ya aplica BOA_ADD_OFFSET a los DN aunque raster:bands declare -0.1
    if item["properties"].get("earthsearch:boa_offset_applied"):
        return 1e-4, 0.0
    pb = str(item["properties"].get("s2:processing_baseline", "00.00"))
    return 1e-4, (-0.1 if pb >= "04.00" else 0.0)


def nbr_sentinel2(ctx, rango, nubes_max=20, etiqueta=""):
    """NBR de la mejor fecha del rango (mosaico del mismo día, nubes enmascaradas)."""
    items = stac_buscar(EARTH_SEARCH, ["sentinel-2-l2a"], ctx.aoi_ll, fecha=rango,
                        consulta={"eo:cloud_cover": {"lt": nubes_max}}, log=ctx.log)
    if not items:
        raise RuntimeError(f"Sin escenas Sentinel-2 {etiqueta} en {rango} con nubes < {nubes_max}%")
    por_dia = defaultdict(list)
    for it in items:
        por_dia[it["properties"]["datetime"][:10]].append(it)
    dias = sorted(por_dia, key=lambda d: max(i["properties"].get("eo:cloud_cover", 100)
                                             for i in por_dia[d]))
    mejor = None
    for dia in dias[:6]:
        nirs, swirs = [], []
        for it in por_dia[dia]:
            esc, off = _escala(it)
            nir = leer_en_grilla(_href(it, "nir", "B08")["href"], ctx.grilla, "bilinear", 0, esc, off)
            sw = leer_en_grilla(_href(it, "swir22", "B12")["href"], ctx.grilla, "bilinear", 0, esc, off)
            scl = leer_en_grilla(_href(it, "scl", "SCL")["href"], ctx.grilla, "near", 0)
            malo = np.isin(scl, (0, 1, 3, 8, 9, 10)) | np.isnan(scl)
            nir[malo] = np.nan
            sw[malo] = np.nan
            nirs.append(nir)
            swirs.append(sw)
            ctx.verificar_cancelacion()
        nir, sw = mosaico(nirs), mosaico(swirs)
        with np.errstate(invalid="ignore", divide="ignore"):
            nbr = (nir - sw) / (nir + sw)
        valido = float(np.isfinite(nbr).mean())
        ctx.log(f"  Sentinel-2 {etiqueta} {dia}: {len(por_dia[dia])} tesela(s), {valido:.0%} válido")
        if mejor is None or valido > mejor[1]:
            mejor = (nbr, valido, dia)
        if valido >= 0.95:
            break
    return mejor[0], mejor[2]


@adaptador("sentinel2_dnbr", "raster", "Sentinel-2 L2A: dNBR pre/post evento", remoto=True)
def sentinel2_dnbr(ctx, nombre, insumo, pre, post, nubes_max=20, **_):
    nbr_pre, d_pre = nbr_sentinel2(ctx, pre, nubes_max, "pre")
    nbr_post, d_post = nbr_sentinel2(ctx, post, nubes_max, "post")
    dnbr = nbr_pre - nbr_post
    meta = Metadato(nombre=nombre, categoria="amenaza", tipo="raster",
                    titulo="Severidad de incendio (dNBR)",
                    fuente="Sentinel-2 L2A (ESA Copernicus, vía Earth Search)",
                    url=EARTH_SEARCH, fecha_dato=f"{d_pre}/{d_post}", resolucion_m=20,
                    unidad="dNBR (adimensional)",
                    licencia="Copernicus Sentinel data (uso libre)", confianza="media",
                    descripcion="NBR pre - NBR post; nubes y sombras enmascaradas con SCL")
    capa = Capa(meta, datos=dnbr)
    ctx.cache["fechas_s2"] = (d_pre, d_post)
    return capa


