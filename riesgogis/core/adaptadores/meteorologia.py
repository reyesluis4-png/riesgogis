# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Adaptadores meteorológicos y de estado actual de la vegetación."""
import os

import numpy as np
from osgeo import ogr, osr

from . import adaptador
from .. import meteo as M
from ..modelo import Capa, Metadato


def escribir_puntos_horarios(met, ruta, capa="meteo"):
    """Una entidad por punto y hora, con campo `hora` (fecha-hora con zona) para animar
    con el Controlador Temporal de QGIS."""
    if os.path.exists(ruta):
        os.remove(ruta)
    ds = ogr.GetDriverByName("GPKG").CreateDataSource(ruta)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    lyr = ds.CreateLayer(capa, srs, ogr.wkbPoint)
    lyr.CreateField(ogr.FieldDefn("punto", ogr.OFTInteger))
    lyr.CreateField(ogr.FieldDefn("hora", ogr.OFTDateTime))
    lyr.CreateField(ogr.FieldDefn("hora_local", ogr.OFTString))
    vars_ = [v for v in M.VARIABLES if v in met.datos]
    for v in vars_:
        lyr.CreateField(ogr.FieldDefn(M.NOMBRES[v], ogr.OFTReal))
    lyr.CreateField(ogr.FieldDefn("regla_30", ogr.OFTInteger))
    d = lyr.GetLayerDefn()
    lyr.StartTransaction()
    for ip in range(len(met.lon)):
        for ih, h in enumerate(met.horas):
            f = ogr.Feature(d)
            f.SetField("punto", ip)
            # hora local del área sin zona (ver salidas.Salida.vector)
            f.SetField("hora", h.year, h.month, h.day, h.hour, h.minute, h.second, 0)
            f.SetField("hora_local", h.strftime("%Y-%m-%d %H:%M"))
            for v in vars_:
                x = met.datos[v][ip, ih]
                if np.isfinite(x):
                    f.SetField(M.NOMBRES[v], float(x))
            t = met.datos["temperature_2m"][ip, ih]
            hr = met.datos["relative_humidity_2m"][ip, ih]
            w = met.datos["wind_speed_10m"][ip, ih]
            f.SetField("regla_30", int(bool(M.regla_30(t, hr, w))))
            g = ogr.Geometry(ogr.wkbPoint)
            g.AddPoint_2D(float(met.lon[ip]), float(met.lat[ip]))
            f.SetGeometry(g)
            lyr.CreateFeature(f)
    lyr.CommitTransaction()
    ds = None
    return ruta


@adaptador("open_meteo", "servicio", "Open-Meteo: pronóstico / pronóstico pasado / observado", remoto=True)
def open_meteo(ctx, nombre, insumo, modo="pronostico", dias=3, inicio=None, fin=None,
               apikey=None, url=None, archivo_json=None, **_):
    dias = int(dias or 3)
    inicio = inicio or None
    fin = fin or None
    met = M.descargar(ctx.aoi_ll, modo, dias, inicio, fin, apikey or os.environ.get("OPENMETEO_APIKEY"),
                      log=ctx.log, url=url, archivo_json=archivo_json or None)
    ctx.log(f"  {len(met.lon)} puntos × {met.n_horas} horas "
            f"({met.horas[0]:%Y-%m-%d %H:%M} → {met.horas[-1]:%Y-%m-%d %H:%M}, UTC{met.utc_offset_s / 3600:+.0f})")
    ruta = escribir_puntos_horarios(met, os.path.join(ctx.carpeta_insumos, f"{nombre}.gpkg"))
    titulos = {"pronostico": "Pronóstico meteorológico", "historico": "Pronóstico pasado (archivo)",
               "observado": "Meteorología observada (reanálisis)"}
    meta = Metadato(nombre=nombre, categoria="amenaza", tipo="vector", titulo=titulos[modo],
                    fuente=met.fuente, url=M.URLS[modo],
                    fecha_dato=f"{met.horas[0]:%Y-%m-%dT%H:%M}/{met.horas[-1]:%Y-%m-%dT%H:%M}",
                    resolucion_m=None, unidad="horario", licencia="CC BY 4.0 (Open-Meteo); "
                    "uso comercial requiere plan", confianza="media",
                    descripcion="Modelos numéricos (best match); precipitación de 15 min estimada desde la horaria")
    return Capa(meta, datos=met, ruta=ruta, capa=nombre)


@adaptador("sentinel2_humedad", "raster", "Sentinel-2: humedad actual de la vegetación (NDMI)", remoto=True)
def sentinel2_humedad(ctx, nombre, insumo, dias_atras=45, hasta=None, nubes_max=20, **_):
    from datetime import date, timedelta
    from .remotos import EARTH_SEARCH, _escala, _href
    from ..grilla import leer_en_grilla, mosaico
    from ..red import stac_buscar
    from collections import defaultdict
    fin = date.fromisoformat(hasta) if hasta else date.today()
    ini = fin - timedelta(days=int(dias_atras))
    items = stac_buscar(EARTH_SEARCH, ["sentinel-2-l2a"], ctx.aoi_ll, fecha=f"{ini}/{fin}",
                        consulta={"eo:cloud_cover": {"lt": nubes_max}}, log=ctx.log)
    if not items:
        raise RuntimeError(f"Sin imágenes Sentinel-2 despejadas entre {ini} y {fin}")
    por_dia = defaultdict(list)
    for it in items:
        por_dia[it["properties"]["datetime"][:10]].append(it)
    mejor = None
    for dia in sorted(por_dia, reverse=True)[:5]:          # la más reciente con buena cobertura
        n_l, s_l = [], []
        for it in por_dia[dia]:
            esc, off = _escala(it)
            n8 = leer_en_grilla(_href(it, "nir08", "B8A")["href"], ctx.grilla, "bilinear", 0, esc, off)
            s11 = leer_en_grilla(_href(it, "swir16", "B11")["href"], ctx.grilla, "bilinear", 0, esc, off)
            scl = leer_en_grilla(_href(it, "scl", "SCL")["href"], ctx.grilla, "near", 0)
            malo = np.isin(scl, (0, 1, 3, 6, 8, 9, 10)) | np.isnan(scl)
            n8[malo] = np.nan
            s11[malo] = np.nan
            n_l.append(n8)
            s_l.append(s11)
        a, b = mosaico(n_l), mosaico(s_l)
        with np.errstate(invalid="ignore", divide="ignore"):
            ndmi = (a - b) / (a + b)
        val = float(np.isfinite(ndmi).mean())
        ctx.log(f"  Sentinel-2 {dia}: {val:.0%} válido")
        if mejor is None or val > mejor[1] + 0.1:
            mejor = (ndmi, val, dia)
        if val >= 0.9:
            break
    meta = Metadato(nombre=nombre, categoria="vulnerabilidad", tipo="raster",
                    titulo=f"Humedad de la vegetación NDMI ({mejor[2]})",
                    fuente="Sentinel-2 L2A (ESA Copernicus, vía Earth Search)", url=EARTH_SEARCH,
                    fecha_dato=mejor[2], resolucion_m=20, unidad="NDMI",
                    licencia="Copernicus Sentinel data (uso libre)", confianza="media",
                    descripcion="(B8A − B11)/(B8A + B11); valores bajos = vegetación seca")
    ctx.cache["fecha_ndmi"] = mejor[2]
    return Capa(meta, datos=mejor[0])
