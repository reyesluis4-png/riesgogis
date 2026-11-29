# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Focos de calor satelitales (NASA FIRMS: VIIRS 375 m, MODIS 1 km; GOES u otros) para
reiniciar una simulación de incendio con el área observada y para validar su avance.

Formato FIRMS: latitude, longitude, acq_date (AAAA-MM-DD), acq_time (HHMM, UTC), instrument,
satellite, scan y track (km, tamaño del píxel). También se acepta una capa de puntos con esos
campos, o con un campo «hora» (fecha y hora local)."""
import csv
from datetime import datetime, timezone

import numpy as np
from osgeo import gdal, ogr, osr

PIXEL_M = {"VIIRS": 375.0, "MODIS": 1000.0, "ABI": 2000.0, "GOES": 2000.0}
SATELITE = {"N": "Suomi NPP", "N20": "NOAA-20", "1": "NOAA-20", "N21": "NOAA-21", "2": "NOAA-21",
            "T": "Terra", "A": "Aqua", "Terra": "Terra", "Aqua": "Aqua"}


def _srs(epsg):
    s = osr.SpatialReference()
    s.ImportFromEPSG(int(epsg))
    s.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return s


def _hora_utc(fecha, hhmm):
    """acq_date + acq_time de FIRMS (UTC) -> datetime con zona UTC."""
    if isinstance(fecha, datetime):
        d = fecha.date()
    elif hasattr(fecha, "year") and not isinstance(fecha, str):
        d = fecha
    else:
        s = str(fecha).strip().replace("/", "-")[:10]
        d = datetime.strptime(s, "%Y-%m-%d").date()
    s = str(hhmm).strip().replace(":", "")
    if "." in s:
        s = s.split(".")[0]
    s = s.zfill(4)
    return datetime(d.year, d.month, d.day, int(s[:2]), int(s[2:4]), tzinfo=timezone.utc)


def _foco(reg, lon, lat, tz_local):
    """Normaliza un registro (dict con claves en minúscula)."""
    instr = str(reg.get("instrument") or reg.get("sensor") or "").upper()
    sensor = next((k for k in PIXEL_M if k in instr), None)
    if sensor is None:
        sensor = "MODIS" if str(reg.get("brightness") or "").strip() else "VIIRS"
    if reg.get("acq_date") not in (None, "") and reg.get("acq_time") not in (None, ""):
        t = _hora_utc(reg["acq_date"], reg["acq_time"])
    else:
        h = reg.get("hora") or reg.get("fecha_hora") or reg.get("datetime")
        if h in (None, ""):
            return None
        if isinstance(h, str):
            h = datetime.fromisoformat(h.strip().replace("T", " ").replace("Z", "+00:00"))
        if h.tzinfo is None:
            h = h.replace(tzinfo=tz_local or timezone.utc)
        t = h.astimezone(timezone.utc)
    px = PIXEL_M[sensor]
    try:
        ancho = float(reg.get("scan")) * 1000.0
        alto = float(reg.get("track")) * 1000.0
        if not (50 < ancho < 10000 and 50 < alto < 10000):
            raise ValueError
    except (TypeError, ValueError):
        ancho = alto = px
    sat = str(reg.get("satellite") or "").strip()
    return dict(lon=float(lon), lat=float(lat), t=t, sensor=sensor,
                satelite=SATELITE.get(sat, sat), ancho_m=ancho, alto_m=alto,
                confianza=str(reg.get("confidence") or "").strip(), frp=reg.get("frp"))


def leer_focos(ruta, capa=None, tz_local=None):
    """Lista de focos (dict lon, lat, t [UTC], sensor, satelite, ancho_m, alto_m, ...)."""
    out = []
    base = str(ruta).split("|")[0]
    if base.lower().endswith((".csv", ".txt")):
        with open(base, newline="", encoding="utf-8-sig") as fh:
            for r in csv.DictReader(fh):
                r = {(k or "").strip().lower(): v for k, v in r.items()}
                lat = r.get("latitude", r.get("lat"))
                lon = r.get("longitude", r.get("lon"))
                if lat in (None, "") or lon in (None, ""):
                    continue
                f = _foco(r, lon, lat, tz_local)
                if f:
                    out.append(f)
        return out
    ds = ogr.Open(base)
    if ds is None:
        raise ValueError(f"No se pudo abrir la capa de focos {base}")
    lyr = ds.GetLayerByName(capa) if capa else ds.GetLayer(0)
    srs = lyr.GetSpatialRef()
    ct = None
    if srs is not None:
        srs = srs.Clone()
        srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        ct = osr.CoordinateTransformation(srs, _srs(4326))
    defn = lyr.GetLayerDefn()
    nombres = [defn.GetFieldDefn(i).GetName() for i in range(defn.GetFieldCount())]
    for feat in lyr:
        r = {}
        for n in nombres:
            i = feat.GetFieldIndex(n)
            if feat.IsFieldSetAndNotNull(i):
                tipo = defn.GetFieldDefn(i).GetType()
                if tipo in (ogr.OFTDate, ogr.OFTDateTime):
                    y, mo, d, hh, mi, ss, tzf = feat.GetFieldAsDateTime(i)
                    v = datetime(y, mo, d, hh, mi, int(ss))
                    if tipo == ogr.OFTDate:
                        v = v.date()
                    elif tzf == 100:
                        v = v.replace(tzinfo=timezone.utc)
                    r[n.lower()] = v
                else:
                    r[n.lower()] = feat.GetField(i)
        geo = feat.GetGeometryRef()
        if geo is not None:
            geo = geo.Clone()
            if ct is not None:
                geo.Transform(ct)
            c = geo.Centroid()
            lon, lat = c.GetX(), c.GetY()
        else:
            lat, lon = r.get("latitude", r.get("lat")), r.get("longitude", r.get("lon"))
            if lat is None or lon is None:
                continue
        f = _foco(r, lon, lat, tz_local)
        if f:
            out.append(f)
    return out


def a_local(t, tz_local):
    """datetime UTC -> hora local naive (como la meteorología de RiesgoGIS)."""
    return t.astimezone(tz_local).replace(tzinfo=None) if tz_local else t.replace(tzinfo=None)


def pasadas(focos):
    """Agrupa por satélite y hora: [(hora UTC, sensor, satélite, [focos])], en orden de tiempo."""
    g = {}
    for f in focos:
        g.setdefault((f["t"], f["sensor"], f["satelite"]), []).append(f)
    return [(k[0], k[1], k[2], v) for k, v in sorted(g.items(), key=lambda x: x[0][0])]


def _rect_celdas(focos, g):
    """Para cada foco: (fila0, fila1, col0, col1) de las celdas que cubre su píxel."""
    if not focos:
        return []
    ct = osr.CoordinateTransformation(_srs(4326), _srs(g.epsg))
    gt = g.geotransform
    out = []
    for f in focos:
        x, y, _ = ct.TransformPoint(f["lon"], f["lat"])
        hx, hy = f["ancho_m"] / 2.0, f["alto_m"] / 2.0
        c0 = int(np.floor((x - hx - gt[0]) / gt[1]))
        c1 = int(np.ceil((x + hx - gt[0]) / gt[1]))
        r0 = int(np.floor((y + hy - gt[3]) / gt[5]))
        r1 = int(np.ceil((y - hy - gt[3]) / gt[5]))
        out.append((max(r0, 0), min(r1, g.alto), max(c0, 0), min(c1, g.ancho)))
    return out


def _dilatar(m, n):
    for _ in range(n):
        s = m.copy()
        s[1:, :] |= m[:-1, :]
        s[:-1, :] |= m[1:, :]
        s[:, 1:] |= m[:, :-1]
        s[:, :-1] |= m[:, 1:]
        m = s
    return m


def _rellenar(m, g):
    """Rellena los huecos interiores (área ya quemada que no aparece como foco activo)."""
    if not m.any():
        return m
    mem = gdal.GetDriverByName("MEM").Create("", g.ancho, g.alto, 1, gdal.GDT_Byte)
    mem.SetGeoTransform(g.geotransform)
    mem.SetProjection(g.wkt)
    b = mem.GetRasterBand(1)
    b.WriteArray(m.astype("uint8"))
    drv = ogr.GetDriverByName("MEM") or ogr.GetDriverByName("Memory")
    if not drv.GetMetadataItem("DCAP_VECTOR"):
        drv = ogr.GetDriverByName("Memory")
    vds = drv.CreateDataSource("")
    vl = vds.CreateLayer("p", _srs(g.epsg), ogr.wkbPolygon)
    vl.CreateField(ogr.FieldDefn("v", ogr.OFTInteger))
    gdal.Polygonize(b, b, vl, 0, ["8CONNECTED=8"])
    out_l = vds.CreateLayer("e", _srs(g.epsg), ogr.wkbPolygon)
    for f in vl:
        geo = f.GetGeometryRef()
        anillo = geo.GetGeometryRef(0)
        p = ogr.Geometry(ogr.wkbPolygon)
        p.AddGeometry(anillo.Clone())
        nf = ogr.Feature(out_l.GetLayerDefn())
        nf.SetGeometry(p)
        out_l.CreateFeature(nf)
    r = gdal.GetDriverByName("MEM").Create("", g.ancho, g.alto, 1, gdal.GDT_Byte)
    r.SetGeoTransform(g.geotransform)
    r.SetProjection(g.wkt)
    gdal.RasterizeLayer(r, [1], out_l, burn_values=[1], options=["ALL_TOUCHED=FALSE"])
    return m | (r.GetRasterBand(1).ReadAsArray() > 0)


def mascara_focos(focos, g, cierre_m=375.0, rellenar=True):
    """Área observada: píxeles de los focos (con su tamaño real), unidos con un cierre
    morfológico de `cierre_m` (los píxeles VIIRS de una misma línea de fuego no siempre se
    tocan) y con los huecos interiores rellenos."""
    m = np.zeros((g.alto, g.ancho), bool)
    for r0, r1, c0, c1 in _rect_celdas(focos, g):
        if r1 > r0 and c1 > c0:
            m[r0:r1, c0:c1] = True
    n = int(round(cierre_m / 2.0 / g.res))
    if n > 0 and m.any():
        m = ~_dilatar(~_dilatar(m, n), n)
    if rellenar:
        m = _rellenar(m, g)
    return m


def llegada_en_focos(t, focos, g):
    """Minutos de llegada simulados en el píxel de cada foco (mínimo dentro del píxel)."""
    out = []
    for r0, r1, c0, c1 in _rect_celdas(focos, g):
        if r1 > r0 and c1 > c0:
            w = t[r0:r1, c0:c1]
            out.append(float(np.nanmin(np.where(np.isfinite(w), w, np.inf))))
        else:
            out.append(np.inf)
    return out


def validar_por_pasada(t, inicio_local, focos, g, tz_local, duracion_min, valido=None, base=None):
    """Compara la simulación con cada pasada posterior al inicio: área observada acumulada
    hasta esa pasada vs. área simulada a esa hora (Dice) y % de focos de la pasada alcanzados
    por el fuego simulado a tiempo. Con `base` (área observada al reiniciar) se mide además el
    acierto en el área NUEVA, que es lo que un pronóstico debe anticipar."""
    filas = []
    ha = g.res ** 2 / 1e4
    for tu, sensor, sat, fs in pasadas(focos):
        tl = a_local(tu, tz_local)
        m = (tl - inicio_local).total_seconds() / 60.0
        if m <= 0 or m > duracion_min:
            continue
        hasta = [f for f in focos if f["t"] <= tu]
        obs = mascara_focos(hasta, g)
        if valido is not None:
            obs &= valido
        sim = np.isfinite(t) & (t <= m)
        tp = int((obs & sim).sum())
        lleg = llegada_en_focos(t, fs, g)
        a_tiempo = sum(1 for x in lleg if x <= m)
        fila = dict(hora_local=f"{tl:%d-%m %H:%M}", horas=round(m / 60.0, 2), sensor=sensor, satelite=sat,
                    focos=len(fs), alcanzados_pct=round(100.0 * a_tiempo / max(len(fs), 1), 1),
                    observada_ha=round(obs.sum() * ha), simulada_ha=round(sim.sum() * ha),
                    dice=round(2.0 * tp / max(obs.sum() + sim.sum(), 1), 3))
        if base is not None:
            go, gs = obs & ~base, sim & ~base
            tn = int((go & gs).sum())
            fila.update(nueva_observada_ha=round(go.sum() * ha), nueva_simulada_ha=round(gs.sum() * ha),
                        nueva_acierto_pct=round(100.0 * tn / max(go.sum(), 1), 1),
                        nueva_precision_pct=round(100.0 * tn / max(gs.sum(), 1), 1),
                        persistencia_dice=round(2.0 * int((obs & base).sum()) / max(obs.sum() + base.sum(), 1), 3))
        filas.append(fila)
    return filas


def validar_conjunto(T, inicio_local, focos, g, tz_local, duracion_min, valido=None, base=None):
    """Para un conjunto de simulaciones (T: miembros × filas × columnas, minutos): por pasada,
    qué parte del área nueva observada cae en la zona de probabilidad ≥ 10 % y ≥ 50 %, cuánta
    área marca cada zona y su precisión."""
    filas = []
    ha = g.res ** 2 / 1e4
    b = base if base is not None else np.zeros((g.alto, g.ancho), bool)
    for tu, sensor, sat, fs in pasadas(focos):
        tl = a_local(tu, tz_local)
        m = (tl - inicio_local).total_seconds() / 60.0
        if m <= 0 or m > duracion_min:
            continue
        obs = mascara_focos([f for f in focos if f["t"] <= tu], g)
        if valido is not None:
            obs &= valido
        go = obs & ~b
        P = (np.isfinite(T) & (T <= m)).mean(axis=0)
        fila = dict(hora_local=f"{tl:%d-%m %H:%M}", horas=round(m / 60.0, 2), satelite=sat,
                    nueva_observada_ha=round(go.sum() * ha))
        for u, k in ((0.1, "p10"), (0.5, "p50")):
            z = (P >= u) & ~b
            tp = int((go & z).sum())
            fila[f"area_{k}_ha"] = round(z.sum() * ha)
            fila[f"cubre_{k}_pct"] = round(100.0 * tp / max(go.sum(), 1), 1)
            fila[f"precision_{k}_pct"] = round(100.0 * tp / max(z.sum(), 1), 1)
        filas.append(fila)
    return filas
