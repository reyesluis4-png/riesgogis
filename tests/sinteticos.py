# SPDX-License-Identifier: GPL-3.0-or-later
"""Datos sintéticos compartidos por las pruebas. Ninguna prueba usa internet.

Dos zonas de prueba:
- BASE: relieve que sube hacia el este con mar al oeste (EPSG:4326), quemado dNBR, edificios,
  carta oficial, lago, catastro CONAF, manzanas del Censo, red vial y servicios (formato Overpass).
- FUEGO: grilla UTM 19S de 3,6 km con pradera, plantación y una franja de agua, más meteorología
  horaria en el formato de Open-Meteo.
"""
import json
import os
import sys

import numpy as np
from osgeo import gdal, ogr, osr

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if RAIZ not in sys.path:
    sys.path.insert(0, RAIZ)
gdal.UseExceptions()

AOI = (-71.56, -33.10, -71.40, -32.99)
EPSG_UTM = 32719
X0, Y0 = 260000.0, 6330000.0          # esquina suroeste de la zona FUEGO


def srs(epsg):
    s = osr.SpatialReference()
    s.ImportFromEPSG(epsg)
    s.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return s


def raster(ruta, arr, gt, epsg=4326, nodata=-9999):
    ds = gdal.GetDriverByName("GTiff").Create(ruta, arr.shape[1], arr.shape[0], 1, gdal.GDT_Float32)
    ds.SetGeoTransform(gt)
    ds.SetProjection(srs(epsg).ExportToWkt())
    if nodata is not None:
        ds.GetRasterBand(1).SetNoDataValue(nodata)
    ds.GetRasterBand(1).WriteArray(arr.astype("float32"))
    ds = None
    return ruta


def _poligono(lyr, wkt, **campos):
    f = ogr.Feature(lyr.GetLayerDefn())
    for k, v in campos.items():
        f.SetField(k, v)
    f.SetGeometry(ogr.CreateGeometryFromWkt(wkt))
    lyr.CreateFeature(f)


def _caja(w, s, e, n):
    return f"POLYGON(({w} {s},{e} {s},{e} {n},{w} {n},{w} {s}))"


def crear_base(d):
    b = (AOI[0] - 0.01, AOI[1] - 0.01, AOI[2] + 0.01, AOI[3] + 0.01)
    ny, nx = 500, 700
    lon = np.linspace(b[0], b[2], nx)
    lat = np.linspace(b[3], b[1], ny)
    LON, LAT = np.meshgrid(lon, lat)
    u = (LON - b[0]) / (b[2] - b[0])
    v = (LAT - b[1]) / (b[3] - b[1])
    z = 500 * u ** 1.2 + 90 * u * np.abs(np.sin(v * 14 + 1.5 * np.sin(u * 9)))
    z[u < 0.08] = -9999                                       # mar al oeste
    gt = (b[0], (b[2] - b[0]) / nx, 0, b[3], 0, -(b[3] - b[1]) / ny)
    raster(f"{d}/dem.tif", z, gt)
    r = np.hypot((u - 0.55) / 0.2, (v - 0.5) / 0.3)
    raster(f"{d}/dnbr.tif", np.clip(0.9 * (1 - r), 0, 0.9) + 0.02, gt)
    rng = np.random.default_rng(3)
    ds = ogr.GetDriverByName("GPKG").CreateDataSource(f"{d}/edificios.gpkg")
    lyr = ds.CreateLayer("edificios", srs(4326), ogr.wkbPoint)
    lyr.CreateField(ogr.FieldDefn("tipo", ogr.OFTString))
    for i in range(4000):
        f = ogr.Feature(lyr.GetLayerDefn())
        f.SetField("tipo", "equipamiento" if i % 100 == 0 else "edificio")
        g = ogr.Geometry(ogr.wkbPoint)
        g.AddPoint_2D(rng.uniform(AOI[0], AOI[2]), rng.uniform(AOI[1], AOI[3]))
        f.SetGeometry(g)
        lyr.CreateFeature(f)
    _poligono(ds.CreateLayer("oficial", srs(4326), ogr.wkbPolygon), _caja(-71.55, -33.06, -71.52, -33.03))
    _poligono(ds.CreateLayer("lago", srs(4326), ogr.wkbPolygon), _caja(-71.47, -33.07, -71.44, -33.05))
    veg = ds.CreateLayer("veg", srs(4326), ogr.wkbPolygon)
    for c in ("uso", "subuso"):
        veg.CreateField(ogr.FieldDefn(c, ogr.OFTString))
    _poligono(veg, _caja(-71.57, -33.11, -71.48, -32.98), uso="Áreas Urbanas e Industriales",
              subuso="Ciudades, Pueblos, Zonas Industriales")
    _poligono(veg, _caja(-71.48, -33.11, -71.39, -32.98), uso="Bosques", subuso="Plantación")
    ds = None
    # manzanas del Censo 2024: cuadrícula de 12 × 8 con población variable
    ds = ogr.GetDriverByName("GPKG").CreateDataSource(f"{d}/manzanas.gpkg")
    lyr = ds.CreateLayer("manzanas", srs(4326), ogr.wkbMultiPolygon)
    for nombre, tipo in (("manzent", ogr.OFTString), ("n_per", ogr.OFTInteger), ("n_edad_60_mas", ogr.OFTInteger),
                         ("n_vp", ogr.OFTInteger), ("n_dificultad_mover", ogr.OFTInteger)):
        lyr.CreateField(ogr.FieldDefn(nombre, tipo))
    k = 0
    for i in range(12):
        for j in range(8):
            w = -71.545 + i * 0.012
            s = -33.09 + j * 0.011
            g = ogr.CreateGeometryFromWkt(_caja(w, s, w + 0.009, s + 0.008))
            f = ogr.Feature(lyr.GetLayerDefn())
            f.SetField("manzent", f"0510100{k:04d}")
            f.SetField("n_per", 50 + 10 * j)
            f.SetField("n_edad_60_mas", 10 + j)
            f.SetField("n_vp", 20 + 3 * j)
            f.SetField("n_dificultad_mover", 2)
            f.SetGeometry(ogr.ForceToMultiPolygon(g))
            lyr.CreateFeature(f)
            k += 1
    ds = None
    # red vial y servicios en el formato de Overpass («out geom» / «out center»)
    el = []
    n = 0
    for i in range(14):                                            # calles norte-sur
        x = AOI[0] + 0.005 + i * 0.011
        n += 1
        el.append({"type": "way", "id": n, "tags": {"highway": "residential" if i % 4 else "primary"},
                   "geometry": [{"lon": x, "lat": AOI[1] + 0.002 + t * 0.0105} for t in range(11)]})
    for j in range(11):                                            # calles este-oeste
        y = AOI[1] + 0.002 + j * 0.0105
        n += 1
        el.append({"type": "way", "id": n, "tags": {"highway": "residential" if j % 3 else "secondary"},
                   "geometry": [{"lon": AOI[0] + 0.005 + t * 0.011, "lat": y} for t in range(14)]})
    el.append({"type": "node", "id": 9001, "lat": AOI[1] + 0.0525, "lon": AOI[0] + 0.071, "tags": {"emergency": "assembly_point"}})
    json.dump({"elements": el}, open(f"{d}/red_overpass.json", "w"))
    serv = [{"type": "node", "id": 1, "lat": -33.045, "lon": -71.50, "tags": {"amenity": "fire_station", "name": "1.ª Compañía"}},
            {"type": "node", "id": 2, "lat": -33.03, "lon": -71.44, "tags": {"amenity": "fire_station", "name": "Central de Alarmas"}},
            {"type": "node", "id": 3, "lat": -33.06, "lon": -71.47, "tags": {"amenity": "hospital", "name": "Hospital"}},
            {"type": "node", "id": 4, "lat": -33.02, "lon": -71.52, "tags": {"amenity": "police", "name": "Comisaría"}}]
    json.dump({"elements": serv}, open(f"{d}/servicios_overpass.json", "w"))
    return d


def crear_fuego(d):
    """Pradera al sur, plantación al norte, franja de agua entre ambas; sube hacia el norte;
    meteorología del 2 y 3 de febrero de 2024 con viento del sur."""
    w = h = 120
    z = np.tile(np.linspace(0, 200, h)[::-1, None], (1, w))
    raster(f"{d}/dem.tif", z, (X0, 30.0, 0, Y0 + h * 30.0, 0, -30.0), EPSG_UTM, None)
    ds = ogr.GetDriverByName("GPKG").CreateDataSource(f"{d}/conaf.gpkg")
    lyr = ds.CreateLayer("vegetacion", srs(EPSG_UTM), ogr.wkbPolygon)
    for c in ("uso", "subuso", "estructura", "cobertura", "tipo_fores", "especi1_ci"):
        lyr.CreateField(ogr.FieldDefn(c, ogr.OFTString))

    def pol(x0, y0, x1, y1, **v):
        _poligono(lyr, _caja(X0 + x0, Y0 + y0, X0 + x1, Y0 + y1), **v)
    pol(0, 0, 3600, 2400, uso="Praderas y Matorrales", subuso="Praderas", estructura="Praderas Anuales")
    pol(0, 2400, 3600, 3600, uso="Bosques", subuso="Plantación", estructura="Adulta", especi1_ci="Eucalyptus globulus")
    pol(0, 1500, 3600, 1590, uso="Cuerpos de Agua", subuso="Lagos, Lagunas, Embalses, Tranques")
    ds = None
    ct = osr.CoordinateTransformation(srs(EPSG_UTM), srs(4326))
    lo0, la0, _ = ct.TransformPoint(X0 + 30, Y0 + 30)
    lo1, la1, _ = ct.TransformPoint(X0 + 3570, Y0 + 3570)
    horas = [f"2024-02-02T{x:02d}:00" for x in range(24)] + [f"2024-02-03T{x:02d}:00" for x in range(24)]
    pts = [dict(latitude=la, longitude=lo, utc_offset_seconds=-10800, hourly=dict(
        time=horas, temperature_2m=[30.0] * 48, relative_humidity_2m=[30.0] * 48, precipitation=[0.0] * 48,
        wind_speed_10m=[20.0] * 48, wind_gusts_10m=[45.0] * 48, wind_direction_10m=[180.0] * 48,
        freezing_level_height=[4000.0] * 48)) for la in (la0, la1) for lo in (lo0, lo1)]
    json.dump(pts, open(f"{d}/meteo.json", "w"))
    ig = ct.TransformPoint(X0 + 1800, Y0 + 900)
    return dict(dir=d, aoi=(lo0, la0, lo1, la1), ignicion=[ig[0], ig[1]],
                fuentes={"dem": f"{d}/dem.tif", "vegetacion": f"{d}/conaf.gpkg",
                         "meteo": {"adaptador": "open_meteo", "modo": "historico", "archivo_json": f"{d}/meteo.json"},
                         "exposicion": "ninguna"})


def focos_csv(d, nombre="focos.csv"):
    """Focos FIRMS sintéticos: anillo de píxeles VIIRS de 1,2 km alrededor de la ignición a las
    14:47 (17:47 UTC) y tres focos al norte a las 17:10 (20:10 UTC)."""
    ct = osr.CoordinateTransformation(srs(EPSG_UTM), srs(4326))
    filas = []
    for dx in range(-600, 601, 300):
        for dy in range(-600, 601, 300):
            if max(abs(dx), abs(dy)) == 600:
                lo, la, _ = ct.TransformPoint(X0 + 1800 + dx, Y0 + 900 + dy)
                filas.append(f"{la:.5f},{lo:.5f},2024-02-02,1747,1,VIIRS,0.38,0.36,n")
    for dx in (-300, 0, 300):
        lo, la, _ = ct.TransformPoint(X0 + 1800 + dx, Y0 + 1500)
        filas.append(f"{la:.5f},{lo:.5f},2024-02-02,2010,N,VIIRS,0.4,0.37,n")
    ruta = f"{d}/{nombre}"
    with open(ruta, "w") as fh:
        fh.write("latitude,longitude,acq_date,acq_time,satellite,instrument,scan,track,confidence\n" + "\n".join(filas))
    return ruta
