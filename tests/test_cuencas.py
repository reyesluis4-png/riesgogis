# SPDX-License-Identifier: GPL-3.0-or-later
"""Cuencas aportantes a puntos críticos sobre un valle en V sintético que drena al sur."""
import numpy as np
from osgeo import gdal, ogr

from sinteticos import raster, srs
from riesgogis.core.hidrologia import AguasArriba, RedHidrica, ajustar_a_cauce
from riesgogis.core.pipeline import ejecutar

AOI_V = (-71.50, -33.06, -71.46, -33.02)
LON_C = -71.48                                   # eje del valle


def _valle(d):
    b = (AOI_V[0] - 0.005, AOI_V[1] - 0.005, AOI_V[2] + 0.005, AOI_V[3] + 0.005)
    ny, nx = 300, 300
    lon = np.linspace(b[0], b[2], nx)
    lat = np.linspace(b[3], b[1], ny)
    LON, LAT = np.meshgrid(lon, lat)
    z = 100 + 3000 * (LAT - b[1]) + 6000 * np.abs(LON - LON_C)
    raster(f"{d}/valle.tif", z, (b[0], (b[2] - b[0]) / nx, 0, b[3], 0, -(b[3] - b[1]) / ny))
    ds = ogr.GetDriverByName("GPKG").CreateDataSource(f"{d}/puntos.gpkg")
    lyr = ds.CreateLayer("puntos", srs(4326), ogr.wkbPoint)
    for c in ("nombre", "tipo"):
        lyr.CreateField(ogr.FieldDefn(c, ogr.OFTString))
    for nombre, tipo, x, y in (("Escuela del valle", "school", LON_C + 0.0004, AOI_V[1] + 0.004),
                               ("Posta en la ladera", "clinic", AOI_V[2] - 0.001, AOI_V[3] - 0.001),
                               ("Fuera del área", "police", -71.30, -33.04)):
        f = ogr.Feature(lyr.GetLayerDefn())
        f.SetField("nombre", nombre)
        f.SetField("tipo", tipo)
        f.SetGeometry(ogr.CreateGeometryFromWkt(f"POINT({x} {y})"))
        lyr.CreateFeature(f)
    ds = None


def test_cuenca_coincide_con_acumulacion():
    rng = np.random.default_rng(3)
    y, x = np.mgrid[0:80, 0:90]
    dem = 300 - 2.0 * y + 0.6 * np.abs(x - 45) + rng.normal(0, 0.2, y.shape)
    red = RedHidrica(dem, 30.0)
    aa = AguasArriba(red.abajo)
    for idx in (79 * 90 + 45, 40 * 90 + 20, 10 * 90 + 70):
        s = ajustar_a_cauce(red.area_m2, dem.shape, idx, 2)
        c = aa.cuenca(s)
        assert c.size == len(set(c.tolist()))                      # sin celdas repetidas
        assert c.size * 900 == round(red.area_m2[s])               # igual al área acumulada
        assert red.area_m2[s] >= red.area_m2[idx]                  # el ajuste busca el cauce


def test_orden(tmp_path):
    _valle(tmp_path)
    r = ejecutar("cuencas_puntos", AOI_V, f"{tmp_path}/r", res=30, log=lambda m: None,
                 fuentes={"dem": f"{tmp_path}/valle.tif",
                          "puntos": {"adaptador": "vector_local", "ruta": f"{tmp_path}/puntos.gpkg",
                                     "capa": "puntos"},
                          "agua": "ninguna"},
                 params={"radio_ajuste_m": 90, "area_min_km2": 0.2})
    s = r.resumen
    assert s["puntos"] == 2 and s["con_cuenca"] == 1 and s["sin_cauce"] == 1, s
    gp = ogr.Open(f"{tmp_path}/r/resultados.gpkg")
    cu = gp.GetLayerByName("cuencas_aportantes")
    f = cu.GetNextFeature()
    assert f["nombre"] == "Escuela del valle" and f["estado"] == "ok" and f["tipo"] == "colegio"
    assert 0 < f["ajuste_m"] <= 90                                 # se movió al eje del valle
    area_aoi = (AOI_V[2] - AOI_V[0]) * 93.4 * (AOI_V[3] - AOI_V[1]) * 111.2
    assert 0.6 * area_aoi < f["area_km2"] < area_aoi                # casi todo el valle drena a la escuela
    assert abs(f.GetGeometryRef().GetArea() / 1e6 - f["area_km2"]) < 0.01
    assert f["desnivel_m"] > 50 and f["melton"] > 0
    sal = {g["nombre"]: g["estado"] for g in gp.GetLayerByName("salidas_ajustadas")}
    assert sal == {"Escuela del valle": "ok", "Posta en la ladera": "sin_cauce"}
    n = gdal.Open(f"{tmp_path}/r/puntos_aguas_abajo.tif").ReadAsArray()
    assert n.max() == 1 and (n == 1).sum() * 900 / 1e6 == f["area_km2"]
    rep = open(f"{tmp_path}/r/reporte.md", encoding="utf-8").read()
    assert "Escuela del valle" in rep and "Melton" in rep
