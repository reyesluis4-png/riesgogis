# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Escritura estandarizada de resultados: GeoTIFF + estilo, GeoPackage con capas
vectoriales y tablas de metadatos (rg_capas, rg_ejecuciones), resumen y reporte."""
import json
import os
from datetime import datetime

import numpy as np
from osgeo import ogr, osr

from .estilos import escribir_qml
from .grilla import escribir_tif
from .modelo import Capa, Metadato, VERSION_ESTANDAR, ahora_iso

_OGR_T = {int: ogr.OFTInteger64, float: ogr.OFTReal, str: ogr.OFTString, bool: ogr.OFTInteger}


class Salida:
    def __init__(self, ctx, motor):
        self.ctx = ctx
        self.motor = motor
        self.gpkg = os.path.join(ctx.carpeta, "resultados.gpkg")
        if os.path.exists(self.gpkg):
            os.remove(self.gpkg)
        self.capas = []          # Capas producidas (con meta)
        self.archivos = {}

    # -------------------------------------------------------------- raster
    def raster(self, nombre, arr, titulo, unidad="", estilo=None, dtype="float32",
               nodata=float("nan"), descripcion="", categoria="resultado", confianza="media", bandas=None):
        """`arr` 2D, o 3D (bandas, filas, columnas) con `bandas` = nombre de cada banda."""
        g = self.ctx.grilla
        ruta = os.path.join(self.ctx.carpeta, f"{nombre}.tif")
        arr = np.asarray(arr)
        arr = arr.reshape((-1,) + g.forma) if arr.ndim == 3 else arr.reshape(g.forma)
        escribir_tif(ruta, arr, g, nodata, dtype, bandas or titulo)
        if estilo:
            escribir_qml(ruta, estilo)
        meta = Metadato(nombre=nombre, categoria=categoria, tipo="raster", titulo=titulo,
                        fuente=f"RiesgoGIS / motor {self.motor}", url=os.path.basename(ruta),
                        fecha_dato=ahora_iso()[:10], resolucion_m=g.res, unidad=unidad,
                        confianza=confianza, descripcion=descripcion)
        self.capas.append(Capa(meta, ruta=ruta))
        self.archivos[nombre] = ruta
        return ruta

    # -------------------------------------------------------------- vector
    def vector(self, nombre, registros, titulo, geom_tipo=ogr.wkbLineString, srs_epsg=None,
               descripcion="", categoria="resultado", confianza="media"):
        """registros: lista de dicts con clave 'geometria' (ogr.Geometry o WKT)."""
        epsg = srs_epsg or self.ctx.grilla.epsg
        drv = ogr.GetDriverByName("GPKG")
        ds = drv.Open(self.gpkg, 1) if os.path.exists(self.gpkg) else drv.CreateDataSource(self.gpkg)
        srs = osr.SpatialReference()
        srs.ImportFromEPSG(int(epsg))
        lyr = ds.CreateLayer(nombre, srs, geom_tipo, options=["OVERWRITE=YES"])
        campos = []
        for r in registros[:1]:
            for k, v in r.items():
                if k == "geometria":
                    continue
                t = _OGR_T.get(type(v), ogr.OFTReal if v is None else ogr.OFTString)
                if isinstance(v, datetime):
                    t = ogr.OFTDateTime
                if isinstance(v, (np.floating,)):
                    t = ogr.OFTReal
                if isinstance(v, (np.integer,)):
                    t = ogr.OFTInteger64
                lyr.CreateField(ogr.FieldDefn(k, t))
                campos.append(k)
        defn = lyr.GetLayerDefn()
        lyr.StartTransaction()
        for r in registros:
            f = ogr.Feature(defn)
            for k in campos:
                v = r.get(k)
                if v is None or (isinstance(v, float) and not np.isfinite(v)):
                    f.SetFieldNull(k)
                elif isinstance(v, datetime):
                    # hora local del área, sin zona: el Controlador Temporal de QGIS traduce su
                    # filtro a SQL con hora local, y con valores UTC la animación quedaría desfasada
                    f.SetField(k, v.year, v.month, v.day, v.hour, v.minute, v.second, 0)
                else:
                    f.SetField(k, v.item() if hasattr(v, "item") else v)
            gm = r["geometria"]
            f.SetGeometry(ogr.CreateGeometryFromWkt(gm) if isinstance(gm, str) else gm)
            lyr.CreateFeature(f)
        lyr.CommitTransaction()
        ds = None
        meta = Metadato(nombre=nombre, categoria=categoria, tipo="vector", titulo=titulo,
                        fuente=f"RiesgoGIS / motor {self.motor}", url="resultados.gpkg",
                        fecha_dato=ahora_iso()[:10], resolucion_m=self.ctx.grilla.res,
                        confianza=confianza, descripcion=descripcion)
        self.capas.append(Capa(meta, ruta=self.gpkg, capa=nombre))
        self.archivos[nombre] = f"{self.gpkg}|layername={nombre}"
        return self.archivos[nombre]

    # -------------------------------------------------------------- metadatos
    def _tabla(self, ds, nombre, filas):
        lyr = ds.CreateLayer(nombre, None, ogr.wkbNone, options=["OVERWRITE=YES"])
        if not filas:
            return
        for k in filas[0]:
            lyr.CreateField(ogr.FieldDefn(k, ogr.OFTString))
        defn = lyr.GetLayerDefn()
        for fila in filas:
            f = ogr.Feature(defn)
            for k, v in fila.items():
                if v is not None:
                    f.SetField(k, v if isinstance(v, str) else json.dumps(v, ensure_ascii=False))
            lyr.CreateFeature(f)

    def cerrar(self, resultado, params, fuentes):
        from .poblacion import tabla_md
        pob = self.ctx.cache.get("poblacion_expuesta")
        if pob and isinstance(resultado.resumen, dict):
            resultado.resumen["poblacion_expuesta"] = {pob["etiquetas"].get(z, z): d for z, d in pob["zonas"].items()}
        from . import trazabilidad
        from .motores import MOTORES
        motor = MOTORES[self.motor]
        ent = trazabilidad.entorno()
        drv = ogr.GetDriverByName("GPKG")
        ds = drv.Open(self.gpkg, 1) if os.path.exists(self.gpkg) else drv.CreateDataSource(self.gpkg)
        filas = []
        for rol, capas in (("insumo", list(self.ctx.capas.values())), ("salida", self.capas)):
            for c in capas:
                d = c.meta.a_dict()
                d = {k: ("" if v is None else str(v)) for k, v in d.items()}
                d["rol"] = rol
                d["archivo"] = os.path.relpath(c.ruta, self.ctx.carpeta) if c.ruta else ""
                filas.append(d)
        self._tabla(ds, "rg_capas", filas)
        fuentes_txt = {k: (v if isinstance(v, (str, dict)) else str(v)) for k, v in fuentes.items()}
        self._tabla(ds, "rg_ejecuciones", [dict(
            fecha=ahora_iso(), motor=self.motor, version_estandar=VERSION_ESTANDAR,
            aoi_wgs84=json.dumps(self.ctx.aoi_ll), epsg=str(self.ctx.grilla.epsg),
            resolucion_m=str(self.ctx.grilla.res), parametros=json.dumps(params, ensure_ascii=False),
            fuentes=json.dumps(fuentes_txt, ensure_ascii=False),
            resumen=json.dumps(resultado.resumen, ensure_ascii=False),
            avisos=json.dumps(resultado.avisos, ensure_ascii=False),
            version_riesgogis=ent["riesgogis"], entorno=json.dumps(ent, ensure_ascii=False),
            naturaleza=motor.naturaleza, referencias=json.dumps(list(motor.referencias), ensure_ascii=False))])
        ds = None
        with open(os.path.join(self.ctx.carpeta, "resumen.json"), "w", encoding="utf-8") as f:
            json.dump(dict(motor=self.motor, aoi=self.ctx.aoi_ll, parametros=params,
                           resumen=resultado.resumen, avisos=resultado.avisos), f,
                      ensure_ascii=False, indent=2, default=str)
        ruta_md = os.path.join(self.ctx.carpeta, "reporte.md")
        with open(ruta_md, "w", encoding="utf-8") as f:
            f.write(resultado.reporte_md + "\n\n" + (tabla_md(pob) + "\n" if pob else "") + self.tabla_fuentes_md()
                    + "\n\n" + trazabilidad.seccion_reporte(motor, ent) + "\n")
        self.archivos["reporte"] = ruta_md
        entradas = [(n, c.meta.a_dict(), c.ruta) for n, c in self.ctx.capas.items()]
        salidas = [(c.meta.nombre, c.meta.a_dict(), c.ruta) for c in self.capas
                   if c.ruta and not c.ruta.startswith(self.gpkg)]
        salidas += [("resultados.gpkg", dict(fuente="RiesgoGIS"), self.gpkg),
                    ("reporte.md", dict(fuente="RiesgoGIS"), ruta_md),
                    ("resumen.json", dict(fuente="RiesgoGIS"), os.path.join(self.ctx.carpeta, "resumen.json"))]
        self.archivos["trazabilidad"] = trazabilidad.escribir(
            self.ctx.carpeta, motor, self.ctx.aoi_ll, params, fuentes, entradas, salidas, ent, ahora_iso())
        resultado.capas = self.capas
        resultado.archivos = self.archivos
        return resultado

    def tabla_fuentes_md(self):
        L = ["## Fuentes y trazabilidad", "",
             "| Insumo | Categoría | Fuente | Fecha del dato | Resolución | Confianza | Oficial | Licencia |",
             "|---|---|---|---|---|---|---|---|"]
        for c in self.ctx.capas.values():
            m = c.meta
            L.append(f"| {m.titulo} | {m.categoria} | {m.fuente} | {m.fecha_dato} | "
                     f"{'' if m.resolucion_m is None else f'{m.resolucion_m:g} m'} | {m.confianza} | "
                     f"{'sí' if m.oficial else 'no'} | {getattr(m, 'licencia', '') or ''} |")
        return "\n".join(L) + "\n"


def evaluar_exposicion(ctx, salida, capa_vec, zonas, nombre_capa="exposicion", atributos=None,
                       solo_en_zona=True):
    """Marca cada elemento expuesto según el valor de las zonas (dict nombre->máscara
    booleana) en su punto interior. Escribe la capa de elementos expuestos y
    devuelve conteos por zona y por 'tipo' (si el vector tiene ese campo)."""
    g = ctx.grilla
    ds = ogr.Open(capa_vec.ruta)
    lyr = ds.GetLayerByName(capa_vec.capa) if capa_vec.capa else ds.GetLayer(0)
    src = lyr.GetSpatialRef()
    dst = osr.SpatialReference()
    dst.ImportFromEPSG(g.epsg)
    dst.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    ct = None
    if src is not None:
        src = src.Clone()
        src.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        if not src.IsSame(dst):
            ct = osr.CoordinateTransformation(src, dst)
    defn = lyr.GetLayerDefn()
    nombres_campos = [defn.GetFieldDefn(i).GetName() for i in range(defn.GetFieldCount())]
    campo_tipo = "tipo" if "tipo" in nombres_campos else None
    conteo = {z: {} for z in zonas}
    total = 0
    registros = []
    for f in lyr:
        gm = f.GetGeometryRef()
        if gm is None:
            continue
        gm = gm.Clone()
        if ct:
            gm.Transform(ct)
        p = gm.PointOnSurface() if gm.GetDimension() == 2 else gm.Centroid()
        if p is None or p.IsEmpty():
            continue
        r, c = g.fila_col(p.GetX(), p.GetY())
        total += 1
        if not (0 <= r < g.alto and 0 <= c < g.ancho):
            continue
        marcas = {z: bool(m[r, c]) for z, m in zonas.items()}
        tipo = (f.GetField(campo_tipo) if campo_tipo else None) or "elemento"
        for z, v in marcas.items():
            if v:
                conteo[z][tipo] = conteo[z].get(tipo, 0) + 1
        if any(marcas.values()) or not solo_en_zona:
            rec = {k: (f.GetField(k) if f.GetField(k) is not None else "") for k in nombres_campos[:12]}
            rec = {k: (v if isinstance(v, (int, float, str)) else str(v)) for k, v in rec.items()}
            rec.update({f"en_{z}": int(v) for z, v in marcas.items()})
            for an, arr in (atributos or {}).items():
                x = arr[r, c]
                if x is None or isinstance(x, datetime):
                    rec[an] = x
                else:
                    rec[an] = float(x) if np.isfinite(x) else None
            rec["geometria"] = p.ExportToWkt()
            registros.append(rec)
    if registros:
        salida.vector(nombre_capa, registros, "Elementos expuestos", geom_tipo=ogr.wkbPoint,
                      categoria="exposicion",
                      descripcion=f"Elementos de '{capa_vec.meta.titulo}' dentro de zonas de impacto")
    return dict(evaluados=total, por_zona=conteo)
