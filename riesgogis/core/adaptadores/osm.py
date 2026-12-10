# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""OpenStreetMap vía Overpass: exposición (edificios + equipamiento crítico),
solo equipamiento crítico, y cuerpos de agua (lagos, embalses, lagunas)."""
import json
import os
import re

import numpy as np
from osgeo import ogr, osr

from . import adaptador
from ..modelo import Capa, Metadato
from ..red import http

OVERPASS = "https://overpass-api.de/api/interpreter"
AMENIDADES_CRITICAS = ("school", "kindergarten", "hospital", "clinic", "fire_station",
                       "police", "social_facility")
AGUA_EXCLUIR = "river|stream|canal|ditch|drain|riverbank|wastewater|fountain"


def _bbox(aoi_ll):
    w, s, e, n = aoi_ll
    return f"{s},{w},{n},{e}"


def q_exposicion(aoi_ll, edificios=True, timeout=240):
    b = _bbox(aoi_ll)
    am = "|".join(AMENIDADES_CRITICAS)
    edif = f'  way["building"]({b});\n' if edificios else ""
    return (f'[out:json][timeout:{timeout}];\n(\n{edif}'
            f'  nwr["amenity"~"^({am})$"]({b});\n);\nout geom;')


def q_agua(aoi_ll, timeout=180):
    b = _bbox(aoi_ll)
    return (f'[out:json][timeout:{timeout}];\n(\n'
            f'  nwr["natural"="water"]["water"!~"^({AGUA_EXCLUIR})$"]({b});\n'
            f'  nwr["landuse"="reservoir"]({b});\n'
            f'  nwr["water"~"^(lake|reservoir|lagoon|pond|basin)$"]({b});\n'
            ');\nout geom;')


def overpass(ctx, consulta, archivo_json=None, guardar_como=None):
    if archivo_json:
        with open(archivo_json, encoding="utf-8") as f:
            return json.load(f), archivo_json
    raw = http(OVERPASS, datos={"data": consulta}, timeout=300, reintentos=3, espera=10,
               log=ctx.log)
    if not raw.lstrip().startswith(b"{"):
        raise ConnectionError("Overpass no devolvió JSON (servidor saturado); reintente más tarde "
                              "o indique un archivo JSON descargado")
    if guardar_como:
        with open(os.path.join(ctx.carpeta_insumos, guardar_como), "wb") as f:
            f.write(raw)
    return json.loads(raw), OVERPASS


def _anillos(segmentos):
    """Une segmentos (listas de coordenadas) por sus extremos en anillos cerrados."""
    segs = [list(s) for s in segmentos if len(s) >= 2]
    anillos = []
    while segs:
        actual = segs.pop(0)
        cambio = True
        while actual[0] != actual[-1] and cambio:
            cambio = False
            for i, s in enumerate(segs):
                if s[0] == actual[-1]:
                    actual += s[1:]
                elif s[-1] == actual[-1]:
                    actual += s[::-1][1:]
                elif s[-1] == actual[0]:
                    actual = s[:-1] + actual
                elif s[0] == actual[0]:
                    actual = s[::-1][:-1] + actual
                else:
                    continue
                segs.pop(i)
                cambio = True
                break
        if len(actual) >= 4 and actual[0] == actual[-1]:
            anillos.append(actual)
    return anillos


def _poligono(anillos):
    mp = ogr.Geometry(ogr.wkbMultiPolygon)
    for a in anillos:
        ring = ogr.Geometry(ogr.wkbLinearRing)
        for x, y in a:
            ring.AddPoint_2D(x, y)
        p = ogr.Geometry(ogr.wkbPolygon)
        p.AddGeometry(ring)
        mp.AddGeometry(p)
    return mp.UnionCascaded() if mp.GetGeometryCount() > 1 else (mp.GetGeometryRef(0).Clone() if mp.GetGeometryCount() else None)


def geometria_elemento(el, area=True):
    """Geometría OGR (WGS84) de un elemento Overpass `out geom`."""
    if el["type"] == "node":
        g = ogr.Geometry(ogr.wkbPoint)
        g.AddPoint_2D(el["lon"], el["lat"])
        return g
    if el["type"] == "way" and el.get("geometry"):
        pts = [(p["lon"], p["lat"]) for p in el["geometry"] if p]
        if area and len(pts) >= 4 and pts[0] == pts[-1]:
            return _poligono([pts])
        if pts:
            g = ogr.Geometry(ogr.wkbPoint)
            g.AddPoint_2D(float(np.mean([p[0] for p in pts])), float(np.mean([p[1] for p in pts])))
            return g
    if el["type"] == "relation" and el.get("members"):
        outer = [[(p["lon"], p["lat"]) for p in m.get("geometry", []) if p]
                 for m in el["members"] if m.get("type") == "way" and m.get("role", "outer") in ("outer", "")]
        an = _anillos(outer)
        if an and area:
            return _poligono(an)
        if el.get("bounds"):
            b = el["bounds"]
            g = ogr.Geometry(ogr.wkbPoint)
            g.AddPoint_2D((b["minlon"] + b["maxlon"]) / 2, (b["minlat"] + b["maxlat"]) / 2)
            return g
    if "center" in el:
        g = ogr.Geometry(ogr.wkbPoint)
        g.AddPoint_2D(el["center"]["lon"], el["center"]["lat"])
        return g
    return None


def _crear_gpkg(ruta, capa, campos):
    if os.path.exists(ruta):
        os.remove(ruta)
    ds = ogr.GetDriverByName("GPKG").CreateDataSource(ruta)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    lyr = ds.CreateLayer(capa, srs, ogr.wkbUnknown)
    for f, t in campos:
        lyr.CreateField(ogr.FieldDefn(f, t))
    return ds, lyr


def osm_a_gpkg(osm, ruta, capa="exposicion"):
    ds, lyr = _crear_gpkg(ruta, capa, [("osm_id", ogr.OFTString), ("tipo", ogr.OFTString),
                                        ("subtipo", ogr.OFTString), ("nombre", ogr.OFTString),
                                        ("fuente", ogr.OFTString)])
    defn = lyr.GetLayerDefn()
    n = 0
    lyr.StartTransaction()
    for el in osm.get("elements", []):
        tags = el.get("tags", {})
        geom = geometria_elemento(el)
        if geom is None:
            continue
        am = tags.get("amenity", "")
        critico = am in AMENIDADES_CRITICAS
        f = ogr.Feature(defn)
        f.SetField("osm_id", f"{el['type']}/{el['id']}")
        f.SetField("tipo", "equipamiento" if critico else "edificio")
        f.SetField("subtipo", am if critico else tags.get("building", ""))
        f.SetField("nombre", tags.get("name", ""))
        f.SetField("fuente", "OpenStreetMap")
        f.SetGeometry(geom)
        lyr.CreateFeature(f)
        n += 1
    lyr.CommitTransaction()
    ds = None
    return n


@adaptador("osm_exposicion", "vector", "OpenStreetMap: edificios y equipamiento crítico", remoto=True)
def osm_exposicion(ctx, nombre, insumo, archivo_json=None, **_):
    osm, url = overpass(ctx, q_exposicion(ctx.aoi_ll), archivo_json, "osm_exposicion.json")
    ruta = os.path.join(ctx.carpeta_insumos, f"{nombre}_osm.gpkg")
    n = osm_a_gpkg(osm, ruta)
    ctx.log(f"  {n} objetos OSM")
    meta = Metadato(nombre=nombre, categoria="exposicion", tipo="vector",
                    titulo="Edificios y equipamiento crítico (OSM)",
                    fuente="OpenStreetMap contributors", url=url,
                    fecha_dato="actual", licencia="ODbL 1.0", confianza="baja",
                    descripcion="Cobertura de edificios incompleta y variable; usar catastro o huellas si existen")
    return Capa(meta, ruta=ruta, capa="exposicion")


@adaptador("osm_equipamiento", "vector",
           "OpenStreetMap: equipamiento crítico (colegios, salud, bomberos, policía)", remoto=True)
def osm_equipamiento(ctx, nombre, insumo, archivo_json=None, **_):
    osm, url = overpass(ctx, q_exposicion(ctx.aoi_ll, edificios=False), archivo_json,
                        "osm_equipamiento.json")
    ruta = os.path.join(ctx.carpeta_insumos, f"{nombre}_osm.gpkg")
    n = osm_a_gpkg(osm, ruta)
    ctx.log(f"  {n} equipamientos OSM")
    meta = Metadato(nombre=nombre, categoria="exposicion", tipo="vector",
                    titulo="Equipamiento crítico (OSM)", fuente="OpenStreetMap contributors",
                    url=url, fecha_dato="actual", licencia="ODbL 1.0", confianza="media",
                    descripcion="Colegios, jardines, salud, bomberos, policía y asistencia social")
    return Capa(meta, ruta=ruta if n else None, capa="exposicion")


@adaptador("osm_agua", "vector", "OpenStreetMap: lagos, embalses y lagunas", remoto=True)
def osm_agua(ctx, nombre, insumo, archivo_json=None, **_):
    osm, url = overpass(ctx, q_agua(ctx.aoi_ll), archivo_json, "osm_agua.json")
    ruta = os.path.join(ctx.carpeta_insumos, f"{nombre}.gpkg")
    ds, lyr = _crear_gpkg(ruta, nombre, [("osm_id", ogr.OFTString), ("nombre", ogr.OFTString)])
    defn = lyr.GetLayerDefn()
    n = 0
    for el in osm.get("elements", []):
        g = geometria_elemento(el)
        if g is None or g.GetDimension() != 2:
            continue
        f = ogr.Feature(defn)
        f.SetField("osm_id", f"{el['type']}/{el['id']}")
        f.SetField("nombre", el.get("tags", {}).get("name", ""))
        f.SetGeometry(g)
        lyr.CreateFeature(f)
        n += 1
    ds = None
    ctx.log(f"  {n} cuerpos de agua")
    meta = Metadato(nombre=nombre, categoria="base", tipo="vector", titulo="Cuerpos de agua (OSM)",
                    fuente="OpenStreetMap contributors", url=url, fecha_dato="actual",
                    licencia="ODbL 1.0", confianza="media",
                    descripcion="Lagos, embalses y lagunas; excluye cauces")
    return Capa(meta, ruta=ruta if n else None, capa=nombre)


def q_red(aoi_ll, timeout=240):
    b = _bbox(aoi_ll)
    return (f'[out:json][timeout:{timeout}];\n(\n'
            f'  way["highway"]({b});\n'
            f'  nwr["emergency"="assembly_point"]({b});\n'
            ');\nout geom;')


def osm_red_a_gpkg(osm, ruta):
    """Capas 'red' (líneas caminables con tipo y ancho) y 'encuentro' (puntos de encuentro)."""
    from ..evacuacion import CAMINABLE, ancho_osm
    ds, lyr = _crear_gpkg(ruta, "red", [("osm_id", ogr.OFTString), ("tipo", ogr.OFTString),
                                        ("ancho", ogr.OFTReal), ("nombre", ogr.OFTString)])
    defn = lyr.GetLayerDefn()
    srs = lyr.GetSpatialRef()
    lp = ds.CreateLayer("encuentro", srs, ogr.wkbPoint)
    for f, t in (("osm_id", ogr.OFTString), ("nombre", ogr.OFTString), ("tsunami", ogr.OFTString),
                 ("fuente", ogr.OFTString)):
        lp.CreateField(ogr.FieldDefn(f, t))
    n_red = n_enc = 0
    ds.StartTransaction()
    for el in osm.get("elements", []):
        t = el.get("tags", {})
        if el["type"] == "way" and t.get("highway") in CAMINABLE and el.get("geometry"):
            if t.get("access") in ("private", "no") and t.get("highway") not in ("footway", "steps"):
                continue
            g = ogr.Geometry(ogr.wkbLineString)
            for p in el["geometry"]:
                g.AddPoint_2D(p["lon"], p["lat"])
            f = ogr.Feature(defn)
            f.SetField("osm_id", f"way/{el['id']}")
            f.SetField("tipo", t["highway"])
            f.SetField("ancho", ancho_osm(t))
            f.SetField("nombre", t.get("name", ""))
            f.SetGeometry(g)
            lyr.CreateFeature(f)
            n_red += 1
        elif t.get("emergency") == "assembly_point":
            g = geometria_elemento(el, area=False)
            if g is None:
                continue
            if g.GetGeometryType() != ogr.wkbPoint:
                g = g.Centroid()
            f = ogr.Feature(lp.GetLayerDefn())
            f.SetField("osm_id", f"{el['type']}/{el['id']}")
            f.SetField("nombre", t.get("name", ""))
            f.SetField("tsunami", t.get("assembly_point:tsunami", ""))
            f.SetField("fuente", t.get("source", "OpenStreetMap"))
            f.SetGeometry(g)
            lp.CreateFeature(f)
            n_enc += 1
    ds.CommitTransaction()
    ds = None
    return n_red, n_enc


@adaptador("osm_red", "vector", "OpenStreetMap: calles, veredas, escaleras y puntos de encuentro", remoto=True)
def osm_red(ctx, nombre, insumo, archivo_json=None, **_):
    osm, url = overpass(ctx, q_red(ctx.aoi_ll), archivo_json, "osm_red.json")
    ruta = os.path.join(ctx.carpeta_insumos, f"{nombre}.gpkg")
    n_red, n_enc = osm_red_a_gpkg(osm, ruta)
    ctx.log(f"  {n_red} vías caminables y {n_enc} puntos de encuentro (OSM)")
    meta = Metadato(nombre=nombre, categoria="base", tipo="vector",
                    titulo="Red peatonal y puntos de encuentro (OSM)",
                    fuente="OpenStreetMap contributors", url=url, fecha_dato="actual",
                    licencia="ODbL 1.0", confianza="media",
                    descripcion="Calles, veredas y escaleras; puntos de encuentro (muchos con fuente SENAPRED)")
    return Capa(meta, ruta=ruta, capa="red")


SERVICIOS = {("amenity", "fire_station"): "bomberos", ("amenity", "hospital"): "salud",
             ("amenity", "clinic"): "salud", ("emergency", "ambulance_station"): "salud",
             ("amenity", "police"): "policia"}


# instalaciones que no despachan carros ni atienden público: no cuentan como base de respuesta
NO_BASE = re.compile(r"central de alarma|entrenamiento|academia|escuela de bomberos|cuartel general|"
                     r"comandancia|administraci", re.I)


def q_servicios(aoi_ll, margen_grados=0.05, timeout=180):
    """Cuarteles de bomberos, hospitales, clínicas, bases de ambulancias y policía (con margen:
    el cuartel más cercano puede estar fuera del área)."""
    a = aoi_ll
    b = f"{a[1] - margen_grados},{a[0] - margen_grados},{a[3] + margen_grados},{a[2] + margen_grados}"
    partes = "".join(f'  nwr["{k}"="{v}"]({b});\n' for k, v in SERVICIOS)
    return f"[out:json][timeout:{timeout}];\n(\n{partes});\nout center tags;"


@adaptador("osm_servicios", "vector", "OpenStreetMap: bomberos, salud y policía", remoto=True)
def osm_servicios(ctx, nombre, insumo, archivo_json=None, **_):
    osm, url = overpass(ctx, q_servicios(ctx.aoi_ll), archivo_json, "osm_servicios.json")
    ruta = os.path.join(ctx.carpeta_insumos, f"{nombre}.gpkg")
    ds, lyr = _crear_gpkg(ruta, "servicios", [("osm_id", ogr.OFTString), ("tipo", ogr.OFTString),
                                             ("nombre", ogr.OFTString)])
    n = {}
    for el in osm.get("elements", []):
        t = el.get("tags", {})
        tipo = next((v for (k, val), v in SERVICIOS.items() if t.get(k) == val), None)
        if tipo is None:
            continue
        if NO_BASE.search(t.get("name", "")):
            n["excluidos"] = n.get("excluidos", 0) + 1
            continue
        if "lat" in el:
            lon, lat = el["lon"], el["lat"]
        elif "center" in el:
            lon, lat = el["center"]["lon"], el["center"]["lat"]
        else:
            g = geometria_elemento(el, area=False)
            if g is None:
                continue
            c = g.Centroid()
            lon, lat = c.GetX(), c.GetY()
        p = ogr.Geometry(ogr.wkbPoint)
        p.AddPoint_2D(lon, lat)
        f = ogr.Feature(lyr.GetLayerDefn())
        f.SetField("osm_id", f"{el['type']}/{el['id']}")
        f.SetField("tipo", tipo)
        f.SetField("nombre", t.get("name", ""))
        f.SetGeometry(p)
        lyr.CreateFeature(f)
        n[tipo] = n.get(tipo, 0) + 1
    ds = None
    ctx.log("  servicios de emergencia (OSM): " + ", ".join(f"{k} {v}" for k, v in n.items()))
    meta = Metadato(nombre=nombre, categoria="base", tipo="vector", titulo="Bomberos, salud y policía (OSM)",
                    fuente="OpenStreetMap contributors", url=url, fecha_dato="actual", licencia="ODbL 1.0",
                    confianza="media", descripcion="amenity=fire_station/hospital/clinic/police, "
                                                   "emergency=ambulance_station")
    return Capa(meta, ruta=ruta, capa="servicios")
