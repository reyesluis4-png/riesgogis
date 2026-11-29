# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Huellas de edificios de Microsoft (Global ML Building Footprints, licencia ODbL),
más el equipamiento crítico de OpenStreetMap (colegios, salud, bomberos…).

Los archivos se publican por tesela quadkey de nivel 9 en
  https://minedbuildings.z5.web.core.windows.net/global-buildings/dataset-links.csv
y se guardan en caché (~/.riesgogis_cache) para no descargarlos en cada corrida."""
import csv
import gzip
import json
import math
import os

from osgeo import ogr

from . import adaptador
from .osm import AMENIDADES_CRITICAS, _crear_gpkg, geometria_elemento, overpass, q_exposicion
from ..modelo import Capa, Metadato
from ..red import http

URL_INDICE_MS = "https://minedbuildings.z5.web.core.windows.net/global-buildings/dataset-links.csv"
NIVEL_QK = 9


def dir_cache():
    d = os.environ.get("RIESGOGIS_CACHE") or os.path.join(os.path.expanduser("~"), ".riesgogis_cache")
    os.makedirs(d, exist_ok=True)
    return d


def tesela(lon, lat, z):
    lat = max(min(lat, 85.0511), -85.0511)
    n = 2 ** z
    x = int((lon + 180) / 360 * n)
    s = math.sin(math.radians(lat))
    y = int((0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * n)
    return min(max(x, 0), n - 1), min(max(y, 0), n - 1)


def quadkey(x, y, z):
    q = []
    for i in range(z, 0, -1):
        d = 0
        m = 1 << (i - 1)
        if x & m:
            d += 1
        if y & m:
            d += 2
        q.append(str(d))
    return "".join(q)


def quadkeys_aoi(aoi_ll, z=NIVEL_QK):
    w, s, e, n = aoi_ll
    x0, y0 = tesela(w, n, z)
    x1, y1 = tesela(e, s, z)
    return {quadkey(x, y, z) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)}


def _descargar_cache(url, nombre, log=None, max_dias=180):
    ruta = os.path.join(dir_cache(), nombre)
    import time
    if os.path.exists(ruta) and (time.time() - os.path.getmtime(ruta)) < max_dias * 86400:
        return ruta
    if log:
        log(f"  descargando {url.rsplit('/', 1)[-1]}")
    data = http(url, timeout=600, reintentos=3, log=log)
    tmp = ruta + ".part"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, ruta)
    return ruta


def indice_ms(log=None, url=None):
    ruta = _descargar_cache(url or URL_INDICE_MS, "ms_dataset_links.csv", log)
    with open(ruta, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _dentro(coords, w, s, e, n):
    x, y = coords[0][0] if isinstance(coords[0][0], list) else coords[0]
    return w <= x <= e and s <= y <= n


@adaptador("ms_edificios", "vector",
           "Microsoft Building Footprints + equipamiento crítico OSM", remoto=True)
def ms_edificios(ctx, nombre, insumo, incluir_equipamiento=True, url_indice=None,
                 archivo_json=None, **_):
    qks = quadkeys_aoi(ctx.aoi_ll)
    filas = [r for r in indice_ms(ctx.log, url_indice) if str(r.get("QuadKey", "")).zfill(NIVEL_QK) in qks]
    if not filas:
        raise RuntimeError("Microsoft Building Footprints no tiene teselas para el área")
    ruta = os.path.join(ctx.carpeta_insumos, f"{nombre}_edificios.gpkg")
    ds, lyr = _crear_gpkg(ruta, "exposicion", [("id", ogr.OFTString), ("tipo", ogr.OFTString),
                                                ("subtipo", ogr.OFTString), ("nombre", ogr.OFTString),
                                                ("altura_m", ogr.OFTReal), ("fuente", ogr.OFTString)])
    defn = lyr.GetLayerDefn()
    w, s, e, n = ctx.aoi_ll
    total = 0
    paises = sorted({r.get("Location", "") for r in filas})
    for r in filas:
        ctx.verificar_cancelacion()
        arch = _descargar_cache(r["Url"], f"ms_{r.get('Location', 'x')}_{r['QuadKey']}.csv.gz", ctx.log)
        lyr.StartTransaction()
        with gzip.open(arch, "rt", encoding="utf-8") as fh:
            for i, linea in enumerate(fh):
                linea = linea.strip()
                if not linea:
                    continue
                ft = json.loads(linea)
                gj = ft.get("geometry") or {}
                cs = gj.get("coordinates")
                if not cs or not _dentro(cs[0] if gj.get("type") == "Polygon" else cs[0][0], w, s, e, n):
                    continue
                f = ogr.Feature(defn)
                f.SetField("id", f"ms/{r['QuadKey']}/{i}")
                f.SetField("tipo", "edificio")
                f.SetField("fuente", "Microsoft Building Footprints")
                h = (ft.get("properties") or {}).get("height")
                if h is not None and h != -1:
                    f.SetField("altura_m", float(h))
                f.SetGeometry(ogr.CreateGeometryFromJson(json.dumps(gj)))
                lyr.CreateFeature(f)
                total += 1
        lyr.CommitTransaction()
    ctx.log(f"  {total} huellas de edificios ({', '.join(paises)})")
    n_eq = 0
    if incluir_equipamiento:
        try:
            osm, _u = overpass(ctx, q_exposicion(ctx.aoi_ll, edificios=False), archivo_json,
                               "osm_equipamiento.json")
            lyr.StartTransaction()
            for el in osm.get("elements", []):
                tags = el.get("tags", {})
                if tags.get("amenity") not in AMENIDADES_CRITICAS:
                    continue
                g = geometria_elemento(el)
                if g is None:
                    continue
                f = ogr.Feature(defn)
                f.SetField("id", f"osm/{el['type']}/{el['id']}")
                f.SetField("tipo", "equipamiento")
                f.SetField("subtipo", tags["amenity"])
                f.SetField("nombre", tags.get("name", ""))
                f.SetField("fuente", "OpenStreetMap")
                f.SetGeometry(g)
                lyr.CreateFeature(f)
                n_eq += 1
            lyr.CommitTransaction()
            ctx.log(f"  {n_eq} equipamientos críticos (OSM)")
        except Exception as ex:
            ctx.aviso(f"Equipamiento crítico OSM omitido: {ex}")
    ds = None
    meta = Metadato(nombre=nombre, categoria="exposicion", tipo="vector",
                    titulo="Huellas de edificios (Microsoft) y equipamiento crítico (OSM)",
                    fuente="Microsoft Global ML Building Footprints; OpenStreetMap",
                    url=URL_INDICE_MS, fecha_dato="2014-2023 (imágenes de origen)",
                    licencia="ODbL 1.0", confianza="media",
                    descripcion="Huellas detectadas por aprendizaje automático sobre imágenes; "
                                "pueden faltar construcciones recientes o reconstruidas")
    return Capa(meta, ruta=ruta, capa="exposicion")


@adaptador("exposicion_auto", "vector",
           "Edificios Microsoft; si no hay acceso, OpenStreetMap", remoto=True)
def exposicion_auto(ctx, nombre, insumo, **op):
    try:
        return ms_edificios(ctx, nombre, insumo, **op)
    except InterruptedError:
        raise
    except Exception as e:
        ctx.aviso(f"Huellas Microsoft no disponibles ({e}); se usa OpenStreetMap.")
        from .osm import osm_exposicion
        return osm_exposicion(ctx, nombre, insumo, **op)
