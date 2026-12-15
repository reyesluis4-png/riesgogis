# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Motor: cuencas aportantes a puntos críticos («¿qué drena hacia aquí?»).

Para cada punto (colegio, hospital, toma de agua, paso bajo nivel...) busca el cauce
más cercano dentro de un radio, delimita toda la superficie que drena hacia él con la
red D8 de RiesgoGIS y la caracteriza: área, desnivel, índice de Melton (Wilford et al.
2004), pendiente media y, si se entrega dNBR, la fracción quemada. Equivale a
«Upslope area» con D8 de QGIS 4.4, pero funciona desde QGIS 3.22 y entrega polígonos
y atributos listos para el informe."""
import numpy as np
from osgeo import gdal, ogr, osr

from . import Motor, registrar
from .aluvion import DNBR_MOD, clase_melton
from ..contexto import Insumo
from ..grilla import _srs
from ..hidrologia import AguasArriba, ajustar_a_cauce, pendiente_grados
from ..modelo import Parametro, Resultado

TIPOS_OSM = {"school": "colegio", "kindergarten": "jardín infantil", "hospital": "hospital",
             "clinic": "centro de salud", "fire_station": "bomberos", "police": "policía",
             "social_facility": "asistencia social"}
CLASE_TXT = {"flujo_detritos": "Flujo de detritos", "crecida_detritos": "Crecida con detritos",
             "crecida": "Crecida (agua)", "": "Sin dato"}


def leer_puntos(ruta, capa, grilla, maximo):
    """Puntos (o punto interior de polígonos) en la grilla: lista de dicts con 'idx' y atributos."""
    ds = ogr.Open(ruta)
    lyr = ds.GetLayerByName(capa) if capa else ds.GetLayer(0)
    dst = _srs(grilla.epsg)
    dst.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    src = lyr.GetSpatialRef()
    ct = None
    if src is not None:
        src = src.Clone()
        src.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        if not src.IsSame(dst):
            ct = osr.CoordinateTransformation(src, dst)
    defn = lyr.GetLayerDefn()
    campos = [defn.GetFieldDefn(i).GetName() for i in range(defn.GetFieldCount())]
    out, fuera = [], 0
    for f in lyr:
        gm = f.GetGeometryRef()
        if gm is None or gm.IsEmpty():
            continue
        gm = gm.Clone()
        if ct:
            gm.Transform(ct)
        p = gm.PointOnSurface() if gm.GetDimension() == 2 else gm.Centroid()
        r, c = grilla.fila_col(p.GetX(), p.GetY())
        if not (0 <= r < grilla.alto and 0 <= c < grilla.ancho):
            fuera += 1
            continue
        attr = {k: f.GetField(k) for k in ("nombre", "tipo", "subtipo") if k in campos}
        out.append(dict(fid=f.GetFID(), idx=r * grilla.ancho + c, x=p.GetX(), y=p.GetY(), **attr))
        if len(out) >= maximo:
            break
    return out, fuera


def poligono_de(celdas, grilla):
    """MultiPolygon de un conjunto de celdas (índices planos), poligonizando solo su ventana."""
    r, c = np.divmod(celdas, grilla.ancho)
    r0, r1, c0, c1 = int(r.min()), int(r.max()) + 1, int(c.min()), int(c.max()) + 1
    m = np.zeros((r1 - r0, c1 - c0), "uint8")
    m[r - r0, c - c0] = 1
    gt = list(grilla.geotransform)
    gt[0] += c0 * gt[1]
    gt[3] += r0 * gt[5]
    mem = gdal.GetDriverByName("MEM").Create("", c1 - c0, r1 - r0, 1, gdal.GDT_Byte)
    mem.SetGeoTransform(gt)
    mem.SetProjection(grilla.wkt)
    b = mem.GetRasterBand(1)
    b.WriteArray(m)
    vds = ogr.GetDriverByName("Memory").CreateDataSource("")
    vl = vds.CreateLayer("c", _srs(grilla.epsg), ogr.wkbPolygon)
    vl.CreateField(ogr.FieldDefn("v", ogr.OFTInteger))
    gdal.Polygonize(b, b, vl, 0)
    multi = ogr.Geometry(ogr.wkbMultiPolygon)
    for f in vl:
        multi.AddGeometry(f.GetGeometryRef().Clone())
    return multi


@registrar
class CuencasPuntosCriticos(Motor):
    id = "cuencas_puntos"
    titulo = "Cuencas aportantes a puntos críticos"
    naturaleza = "modelo"
    referencias = [
        "O'Callaghan, J.F. y Mark, D.M. (1984). The extraction of drainage networks from digital elevation data. Computer Vision, Graphics, and Image Processing 28: 323–344 (dirección de flujo D8).",
        'Barnes, R., Lehman, C. y Mulla, D. (2014). Priority-flood: An optimal depression-filling and watershed-labeling algorithm for digital elevation models. Computers & Geosciences 62: 117–127.',
        'Wilford, D.J. et al. (2004). Landslides 1: 61–66 (índice de Melton y tipo de respuesta de la cuenca).',
        'Hidrología D8 verificada celda a celda contra los algoritmos nativos de QGIS 4.4 (docs/validacion/qgis_44.md).',
    ]
    grupo = "Aluviones e inundaciones"
    descripcion = ("Delimita la superficie que drena hacia cada punto crítico (colegios, salud, "
                   "tomas de agua, pasos bajo nivel) y la caracteriza: área, desnivel, índice de "
                   "Melton y, con dNBR, la fracción quemada. Responde «¿qué drena hacia aquí?».")
    insumos = [
        Insumo("dem", "Modelo digital de elevación", "base", "raster", "copernicus_dem",
               ayuda="Vacío = Copernicus GLO-30. Use GEM-15 o LiDAR para quebradas pequeñas."),
        Insumo("puntos", "Puntos críticos", "exposicion", "vector", "osm_equipamiento",
               ayuda="Vacío = colegios, salud, bomberos y policía de OpenStreetMap. "
                     "Acepta puntos o polígonos (se usa su punto interior)."),
        Insumo("dnbr", "Severidad del incendio (dNBR)", "amenaza", "raster", None, requerido=False,
               ayuda="Opcional. Si se entrega, se calcula la fracción quemada de cada cuenca."),
        Insumo("agua", "Lagos y embalses (se excluyen de la red de drenaje)", "base", "vector",
               "osm_agua", requerido=False, ayuda="Vacío = OpenStreetMap."),
    ]
    parametros = [
        Parametro("radio_ajuste_m", "Radio de búsqueda del cauce (m)", "float", 60.0, 0, 500,
                  ayuda="Cada punto se mueve a la celda con mayor área aportante dentro de este "
                        "radio. 0 = usar la celda del punto tal cual."),
        Parametro("area_min_km2", "Área mínima para reportar la cuenca (km²)", "float", 0.01, 0, 100,
                  ayuda="Puntos en laderas sin quebrada cercana quedan marcados «sin cauce»."),
        Parametro("max_puntos", "Máximo de puntos a analizar", "int", 300, 1, 5000),
    ]

    def ejecutar(self, ctx, salida):
        g = ctx.grilla
        P = {**self.parametros_por_defecto(), **ctx.params}
        dem = ctx.obtener("dem").datos
        ctx.progreso(10)
        cap = ctx.obtener_opcional("puntos")
        avisos = []
        if cap is None:
            raise ValueError("No hay puntos críticos en el área (revise la capa de puntos).")
        puntos, fuera = leer_puntos(cap.ruta, cap.capa, g, int(P["max_puntos"]))
        if fuera:
            avisos.append(f"{fuera} punto(s) fuera del área de análisis se omitieron.")
        if len(puntos) >= int(P["max_puntos"]):
            avisos.append(f"Se analizaron solo los primeros {int(P['max_puntos'])} puntos.")
        red = ctx.red_hidrica()
        ctx.progreso(50)
        aa = AguasArriba(red.abajo)
        valido = np.isfinite(red.lleno.ravel())
        pend = pendiente_grados(dem, g.res).ravel()
        z = dem.ravel()
        dnbr = None
        cap_d = ctx.obtener_opcional("dnbr")
        if cap_d is not None:
            dnbr = np.nan_to_num(cap_d.datos.ravel(), nan=0.0)
        radio = P["radio_ajuste_m"] / g.res
        cuenta = np.zeros(z.size, "uint16")           # cuántos puntos reciben agua de cada celda
        regs_c, regs_s = [], []
        for k, pto in enumerate(puntos):
            ctx.verificar_cancelacion()
            s = ajustar_a_cauce(red.area_m2, g.forma, pto["idx"], radio, valido)
            sx, sy = g.xy_centro(s)
            base = dict(punto=int(pto["fid"]), nombre=str(pto.get("nombre") or ""),
                        tipo=_tipo(pto),
                        ajuste_m=round(float(np.hypot(sx - pto["x"], sy - pto["y"])), 1))
            if not valido[s]:
                regs_s.append(dict(base, estado="sin_dato", area_km2=None, geometria=_pt(sx, sy)))
                continue
            celdas = aa.cuenca(s)
            area = celdas.size * g.res ** 2 / 1e6
            if area < P["area_min_km2"]:
                regs_s.append(dict(base, estado="sin_cauce", area_km2=round(area, 4), geometria=_pt(sx, sy)))
                continue
            cuenta[celdas] += 1
            desnivel = float(np.nanmax(z[celdas]) - z[s])
            melton = desnivel / np.sqrt(area * 1e6)
            cl = clase_melton(melton)
            atr = dict(base, estado="ok", area_km2=round(area, 4), cota_salida_m=round(float(z[s]), 1),
                       desnivel_m=round(desnivel, 1), melton=round(float(melton), 3),
                       clase_melton=CLASE_TXT[cl],
                       pendiente_media_gr=round(float(np.nanmean(pend[celdas])), 1))
            if dnbr is not None:
                atr["quemado_pct"] = round(100 * float((dnbr[celdas] >= 0.10).mean()), 1)
                atr["quemado_mod_alta_pct"] = round(100 * float((dnbr[celdas] >= DNBR_MOD).mean()), 1)
            regs_c.append(dict(atr, geometria=poligono_de(celdas, g)))
            regs_s.append(dict(base, estado="ok", area_km2=atr["area_km2"], geometria=_pt(sx, sy)))
            ctx.progreso(50 + 40 * (k + 1) / max(len(puntos), 1))

        salida.raster("puntos_aguas_abajo", np.where(valido, cuenta, 0).reshape(g.forma),
                      "Puntos críticos que reciben el agua de cada celda", "puntos", "puntos_aguas_abajo", "uint16", 0,
                      descripcion="0 = la celda no drena hacia ningún punto analizado")
        if regs_c:
            regs_c.sort(key=lambda r: -r["area_km2"])        # las grandes abajo al dibujar
            salida.vector("cuencas_aportantes", regs_c, "Cuencas aportantes a puntos críticos",
                          geom_tipo=ogr.wkbMultiPolygon, categoria="amenaza")
        if regs_s:
            salida.vector("salidas_ajustadas", regs_s, "Punto de desagüe ajustado al cauce",
                          geom_tipo=ogr.wkbPoint)
        ok = regs_c
        por_clase = {}
        for r in ok:
            por_clase[r["clase_melton"]] = por_clase.get(r["clase_melton"], 0) + 1
        resumen = dict(puntos=len(puntos), con_cuenca=len(ok),
                       sin_cauce=sum(r["estado"] == "sin_cauce" for r in regs_s),
                       por_clase_melton=por_clase)
        avisos.append("Red D8 de flujo único sobre el DEM: en zonas urbanas planas o con "
                      "colectores de aguas lluvia la cuenca real puede diferir.")
        res = Resultado(self.id, resumen=resumen, avisos=avisos)
        L = [f"# {self.titulo}", "",
             f"- Puntos analizados: {len(puntos)}; con cuenca: {len(ok)}; "
             f"sin cauce cercano: {resumen['sin_cauce']}", "",
             "| Punto | Tipo | Área km² | Desnivel m | Melton | Respuesta probable |"
             + (" % quemado |" if dnbr is not None else ""),
             "|---|---|---|---|---|---|" + ("---|" if dnbr is not None else "")]
        for r in sorted(ok, key=lambda r: -r["melton"])[:40]:
            L.append(f"| {r['nombre'] or r['punto']} | {r['tipo']} | {r['area_km2']} | {r['desnivel_m']} | "
                     f"{r['melton']} | {r['clase_melton']} |"
                     + (f" {r['quemado_pct']} |" if dnbr is not None else ""))
        L += ["", "Melton > 0,6: cuenca propensa a flujos de detritos; 0,3–0,6: crecidas con "
              "detritos; < 0,3: crecidas de agua (Wilford et al. 2004)."]
        L += ["", "## Avisos", ""] + [f"- {a}" for a in avisos] + ["", f"> {self.advertencia}"]
        res.reporte_md = "\n".join(L)
        return res


def _tipo(pto):
    t = str(pto.get("subtipo") or pto.get("tipo") or "")
    return TIPOS_OSM.get(t, t)


def _pt(x, y):
    p = ogr.Geometry(ogr.wkbPoint)
    p.AddPoint_2D(float(x), float(y))
    return p
