# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Grilla de análisis común y lectura/escritura raster con GDAL (incluido en QGIS)."""
import math
import os
from dataclasses import dataclass

import numpy as np
from osgeo import gdal, osr

gdal.UseExceptions()


def _srs(epsg):
    s = osr.SpatialReference()
    s.ImportFromEPSG(int(epsg))
    s.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return s


@dataclass
class Grilla:
    epsg: int
    x0: float          # borde oeste
    y1: float          # borde norte
    res: float
    ancho: int
    alto: int

    @property
    def limites(self):
        return (self.x0, self.y1 - self.alto * self.res,
                self.x0 + self.ancho * self.res, self.y1)

    @property
    def geotransform(self):
        return (self.x0, self.res, 0.0, self.y1, 0.0, -self.res)

    @property
    def wkt(self):
        return _srs(self.epsg).ExportToWkt()

    @property
    def forma(self):
        return (self.alto, self.ancho)

    def xy_centro(self, idx_plano):
        r, c = divmod(int(idx_plano), self.ancho)
        return (self.x0 + (c + 0.5) * self.res, self.y1 - (r + 0.5) * self.res)

    def fila_col(self, x, y):
        return int((self.y1 - y) // self.res), int((x - self.x0) // self.res)


def utm_epsg_para(lon, lat):
    zona = int((lon + 180) // 6) + 1
    return (32700 if lat < 0 else 32600) + zona


def crear_grilla(aoi_ll, epsg=None, res=30.0):
    """aoi_ll = (oeste, sur, este, norte) en grados WGS84."""
    w, s, e, n = aoi_ll
    if not (w < e and s < n):
        raise ValueError("Extensión inválida (oeste<este y sur<norte)")
    epsg = epsg or utm_epsg_para((w + e) / 2, (s + n) / 2)
    ct = osr.CoordinateTransformation(_srs(4326), _srs(epsg))
    xs, ys = [], []
    for i in range(21):
        t = i / 20
        for lon, lat in ((w + t * (e - w), s), (w + t * (e - w), n),
                         (w, s + t * (n - s)), (e, s + t * (n - s))):
            x, y, _ = ct.TransformPoint(lon, lat)
            xs.append(x)
            ys.append(y)
    x0 = math.floor(min(xs) / res) * res
    y1 = math.ceil(max(ys) / res) * res
    ancho = int(math.ceil((max(xs) - x0) / res))
    alto = int(math.ceil((y1 - min(ys)) / res))
    if ancho * alto > 25_000_000:
        raise ValueError(f"Área demasiado grande ({ancho}x{alto} celdas); aumente la resolución")
    return Grilla(epsg, x0, y1, res, ancho, alto)


def _ruta_gdal(ruta):
    if ruta.startswith(("http://", "https://")):
        return "/vsicurl/" + ruta
    if ruta.startswith("s3://"):                       # bucket público -> HTTPS
        bucket, key = ruta[5:].split("/", 1)
        return f"/vsicurl/https://{bucket}.s3.amazonaws.com/{key}"
    return ruta


def configurar_gdal_red():
    for k, v in (("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR"),
                 ("GDAL_HTTP_MAX_RETRY", "4"), ("GDAL_HTTP_RETRY_DELAY", "2"),
                 ("CPL_VSIL_CURL_ALLOWED_EXTENSIONS", ".tif,.TIF,.tiff")):
        if gdal.GetConfigOption(k) is None:
            gdal.SetConfigOption(k, v)


def leer_en_grilla(ruta, grilla, remuestreo="bilinear", nodata_origen=None,
                   escala=1.0, desplazamiento=0.0, banda=1):
    """Reproyecta (leyendo solo la ventana necesaria) un raster local o remoto
    a la grilla común. Devuelve float32 con NaN como nodata."""
    configurar_gdal_red()
    src = _ruta_gdal(ruta)
    opts = dict(format="MEM", outputBounds=grilla.limites, xRes=grilla.res,
                yRes=grilla.res, dstSRS=f"EPSG:{grilla.epsg}", resampleAlg=remuestreo,
                outputType=gdal.GDT_Float32, dstNodata=float("nan"),
                multithread=True)
    if nodata_origen is not None:
        opts["srcNodata"] = nodata_origen
    ds_in = gdal.Open(src)
    if banda != 1:
        ds_in = gdal.Translate("", ds_in, format="VRT", bandList=[banda])
    ds = gdal.Warp("", ds_in, **opts)
    arr = ds.GetRasterBand(1).ReadAsArray().astype("float32")
    if arr.shape != grilla.forma:                  # seguridad ante redondeos
        out = np.full(grilla.forma, np.nan, "float32")
        h, w = min(arr.shape[0], grilla.alto), min(arr.shape[1], grilla.ancho)
        out[:h, :w] = arr[:h, :w]
        arr = out
    if escala != 1.0 or desplazamiento != 0.0:
        arr = arr * escala + desplazamiento
    return arr


def mosaico(arreglos):
    out = None
    for a in arreglos:
        out = a.copy() if out is None else np.where(np.isnan(out), a, out)
    return out


_DT = {"float32": gdal.GDT_Float32, "uint8": gdal.GDT_Byte, "int32": gdal.GDT_Int32,
       "float64": gdal.GDT_Float64, "uint16": gdal.GDT_UInt16}


def escribir_tif(ruta, arr, grilla, nodata=float("nan"), dtype="float32", descripcion=""):
    os.makedirs(os.path.dirname(os.path.abspath(ruta)), exist_ok=True)
    """`arr` 2D (una banda) o 3D (bandas, filas, columnas); `descripcion` texto o lista por banda."""
    arr = np.asarray(arr)
    capas = arr if arr.ndim == 3 else arr[None]
    descs = descripcion if isinstance(descripcion, (list, tuple)) else [descripcion] * len(capas)
    drv = gdal.GetDriverByName("GTiff")
    ds = drv.Create(ruta, grilla.ancho, grilla.alto, len(capas), _DT[dtype],
                    options=["COMPRESS=DEFLATE", "TILED=YES"] + (["INTERLEAVE=BAND"] if len(capas) > 1 else []))
    ds.SetGeoTransform(grilla.geotransform)
    ds.SetProjection(grilla.wkt)
    for k, (banda, desc) in enumerate(zip(capas, descs), start=1):
        b = ds.GetRasterBand(k)
        if nodata is not None:
            b.SetNoDataValue(float(nodata))
        if desc:
            b.SetDescription(desc)
        b.WriteArray(banda.astype(dtype))
    ds.FlushCache()
    ds = None
    return ruta


def proximidad_m(mascara, grilla):
    """Distancia (m) desde cada celda a la celda True más cercana (GDAL ComputeProximity)."""
    drv = gdal.GetDriverByName("MEM")
    src = drv.Create("", grilla.ancho, grilla.alto, 1, gdal.GDT_Byte)
    src.SetGeoTransform(grilla.geotransform)
    src.SetProjection(grilla.wkt)
    src.GetRasterBand(1).WriteArray(mascara.astype("uint8"))
    dst = drv.Create("", grilla.ancho, grilla.alto, 1, gdal.GDT_Float32)
    dst.SetGeoTransform(grilla.geotransform)
    dst.SetProjection(grilla.wkt)
    gdal.ComputeProximity(src.GetRasterBand(1), dst.GetRasterBand(1),
                          ["VALUES=1", "DISTUNITS=GEO"])
    return dst.GetRasterBand(1).ReadAsArray()


def rasterizar(ruta_vector, grilla, capa=None, filtro_sql=None, todo_tocado=True):
    """Máscara booleana de las geometrías de un vector sobre la grilla."""
    from osgeo import ogr
    ds_v = ogr.Open(ruta_vector)
    lyr = ds_v.GetLayerByName(capa) if capa else ds_v.GetLayer(0)
    if filtro_sql:
        lyr.SetAttributeFilter(filtro_sql)
    drv = gdal.GetDriverByName("MEM")
    dst = drv.Create("", grilla.ancho, grilla.alto, 1, gdal.GDT_Byte)
    dst.SetGeoTransform(grilla.geotransform)
    dst.SetProjection(grilla.wkt)
    gdal.RasterizeLayer(dst, [1], lyr, burn_values=[1],
                        options=["ALL_TOUCHED=TRUE"] if todo_tocado else [])
    return dst.GetRasterBand(1).ReadAsArray().astype(bool)
