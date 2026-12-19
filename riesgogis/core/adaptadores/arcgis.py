# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Servicios ArcGIS REST (FeatureServer / MapServer), muy usados por organismos chilenos.

- `arcgis_rest`: cualquier capa, indicando su URL.
- `shoa_tsunami`: áreas de inundación por tsunami del SHOA (publicadas por BCN-SIIT, nacional).
- `sernageomin_peligros`: busca en el servidor público de SERNAGEOMIN las capas de peligro
  (remoción en masa, inundación, tsunami) que cubren el área y las une en una sola capa.
- `conaf_usos`: usos de la tierra / catastro vegetacional CONAF (IDE Minagri, servidor CIREN).

Las consultas se hacen por extensión del área (envelope WGS84) y por lotes de objectIds,
así funcionan aunque el servicio no soporte paginación. Se pide GeoJSON y, si el servidor
no lo soporta, Esri JSON (OGR lee ambos)."""
import math
import os
import tempfile
import unicodedata
import urllib.parse

from osgeo import ogr, osr

from . import adaptador
from ..modelo import Capa, Metadato
from ..red import http, http_json

URL_SHOA_TSUNAMI = "https://arcgiswebad.bcn.cl/arcgis/rest/services/SIIT/Tsunamis/FeatureServer/1"
URL_SERNAGEOMIN = "https://sdngsig.sernageomin.cl/gissdng/rest/services"
CARPETAS_SERNAGEOMIN = ("Publico", "Peligros_Geologicos", "Geoportal")
URL_CONAF_USOS = "https://esri.ciren.cl/server/rest/services/USOS_DE_LA_TIERRA__CONAF/MapServer"

PALABRAS = {
    "remocion": ("remocion", "flujo", "aluvi", "desliz", "caida de roca", "derrumbe", "detrit"),
    "inundacion": ("inundacion", "anegamiento", "desborde"),
    "tsunami": ("tsunami",),
}
EXCLUIR = ("volcan", "lahar", "piroclast", "lava", "ceniza")


def _norm(t):
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode()
    return t.lower()


def _srs(wkid):
    s = osr.SpatialReference()
    if s.ImportFromEPSG(int(wkid)) != 0:
        return None
    s.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return s


def _wkid(sr):
    if not sr:
        return None
    return sr.get("latestWkid") or sr.get("wkid")


def extension_intersecta(ext, aoi_ll):
    """¿La extensión ArcGIS (con su SR) toca el AOI WGS84? Si no se puede saber, True."""
    try:
        wk = _wkid(ext.get("spatialReference"))
        wk = 3857 if wk in (102100, 102113) else wk
        dst = _srs(wk)
        if dst is None:
            return True
        ct = osr.CoordinateTransformation(_srs(4326), dst)
        w, s, e, n = aoi_ll
        xs, ys = [], []
        for lon, lat in ((w, s), (w, n), (e, s), (e, n), ((w + e) / 2, (s + n) / 2)):
            x, y, _ = ct.TransformPoint(lon, lat)
            xs.append(x)
            ys.append(y)
        return not (max(xs) < ext["xmin"] or min(xs) > ext["xmax"] or
                    max(ys) < ext["ymin"] or min(ys) > ext["ymax"])
    except Exception:
        return True


def _q(url, **params):
    params.setdefault("f", "json")
    return url.rstrip("/") + "?" + urllib.parse.urlencode(params)


def info_capa(url_capa, log=None):
    d = http_json(_q(url_capa), timeout=60, reintentos=2, log=log)
    if "error" in d:
        raise RuntimeError(f"{url_capa}: {d['error'].get('message')}")
    return d


def consultar_capa(url_capa, aoi_ll, destino_gpkg, nombre_capa, where="1=1", campos="*",
                   extra=None, log=None, cancelado=None, info=None):
    """Descarga las entidades de una capa ArcGIS que intersectan el AOI a un GPKG.
    `extra`: dict de atributos constantes a agregar (ej. servicio de origen).
    Devuelve el número de entidades escritas."""
    info = info or info_capa(url_capa, log)
    lote = max(1, min(int(info.get("maxRecordCount") or 1000), 500))
    w, s, e, n = aoi_ll
    filtro = dict(where=where, geometry=f"{w},{s},{e},{n}", geometryType="esriGeometryEnvelope",
                  inSR=4326, spatialRel="esriSpatialRelIntersects")
    ids = http_json(_q(url_capa + "/query", returnIdsOnly="true", **filtro),
                    timeout=120, log=log)
    if "error" in ids:
        raise RuntimeError(f"{url_capa}: {ids['error'].get('message')}")
    ids = sorted(ids.get("objectIds") or [])
    if not ids:
        return 0
    drv = ogr.GetDriverByName("GPKG")
    ds = drv.Open(destino_gpkg, 1) if os.path.exists(destino_gpkg) else drv.CreateDataSource(destino_gpkg)
    lyr = ds.GetLayerByName(nombre_capa)
    n = 0
    tmpdir = tempfile.mkdtemp(prefix="rg_arcgis_")
    for i in range(0, len(ids), lote):
        if cancelado and cancelado():
            raise InterruptedError("Cancelado por el usuario")
        bloque = ids[i:i + lote]
        base = dict(objectIds=",".join(map(str, bloque)), outFields=campos, outSR=4326,
                    returnGeometry="true")
        raw = http(_q(url_capa + "/query", **{**base, "f": "geojson"}), timeout=180, log=log)
        if raw.lstrip()[:1] != b"{" or b'"error"' in raw[:200]:
            raw = http(_q(url_capa + "/query", **{**base, "f": "json"}), timeout=180, log=log)
        ruta = os.path.join(tmpdir, f"lote_{i}.json")
        with open(ruta, "wb") as f:
            f.write(raw)
        src = ogr.Open(ruta)
        if src is None:
            raise RuntimeError(f"Respuesta ilegible de {url_capa}")
        sl = src.GetLayer(0)
        if lyr is None:
            srs4326 = _srs(4326)
            lyr = ds.CreateLayer(nombre_capa, srs4326, ogr.wkbUnknown)
            sd = sl.GetLayerDefn()
            for k in range(sd.GetFieldCount()):
                fd = sd.GetFieldDefn(k)
                lyr.CreateField(ogr.FieldDefn(fd.GetName(), fd.GetType()))
            for k, v in (extra or {}).items():
                lyr.CreateField(ogr.FieldDefn(k, ogr.OFTString))
        ld = lyr.GetLayerDefn()
        presentes = {ld.GetFieldDefn(k).GetName() for k in range(ld.GetFieldCount())}
        sd = sl.GetLayerDefn()
        for k in range(sd.GetFieldCount()):                 # campos nuevos en lotes siguientes
            fd = sd.GetFieldDefn(k)
            if fd.GetName() not in presentes:
                lyr.CreateField(ogr.FieldDefn(fd.GetName(), fd.GetType()))
                presentes.add(fd.GetName())
        ld = lyr.GetLayerDefn()
        lyr.StartTransaction()
        for feat in sl:
            g = feat.GetGeometryRef()
            if g is None:
                continue
            nf = ogr.Feature(ld)
            nf.SetFrom(feat, forgiving=True)
            nf.SetGeometry(g.Clone())
            for k, v in (extra or {}).items():
                nf.SetField(k, str(v))
            lyr.CreateFeature(nf)
            n += 1
        lyr.CommitTransaction()
        src = None
        os.remove(ruta)
    ds = None
    return n


def _meta_oficial(nombre, insumo, titulo, fuente, url, opciones, categoria="amenaza"):
    return Metadato(nombre=nombre, categoria=opciones.get("categoria") or (insumo.categoria if insumo else categoria),
                    tipo="vector", titulo=opciones.get("titulo") or titulo,
                    fuente=opciones.get("fuente") or fuente, url=url,
                    fecha_dato=opciones.get("fecha_dato", ""), licencia=opciones.get("licencia", "Uso público"),
                    confianza=opciones.get("confianza", "alta"),
                    oficial=bool(opciones.get("oficial", True)),
                    descripcion=opciones.get("descripcion", ""))


# --------------------------------------------------------------------- genérico
@adaptador("arcgis_rest", "vector", "Servicio ArcGIS REST (URL de capa)", remoto=True)
def arcgis_rest(ctx, nombre, insumo, url, where="1=1", campos="*", **opciones):
    info = info_capa(url, ctx.log)
    ruta = os.path.join(ctx.carpeta_insumos, f"{nombre}.gpkg")
    if os.path.exists(ruta):
        os.remove(ruta)
    n = consultar_capa(url, ctx.aoi_ll, ruta, nombre, where, campos, log=ctx.log,
                       cancelado=ctx.cancelado, info=info)
    ctx.log(f"  {n} entidades de «{info.get('name', url)}»")
    meta = _meta_oficial(nombre, insumo, info.get("name") or nombre,
                         opciones.get("fuente") or urllib.parse.urlparse(url).netloc, url,
                         {"oficial": False, "confianza": "media", **opciones})
    if n == 0:
        ctx.aviso(f"«{meta.titulo}» no tiene entidades en el área de estudio.")
        return Capa(meta, ruta=None)
    return Capa(meta, ruta=ruta, capa=nombre)


# --------------------------------------------------------------------- SHOA
@adaptador("shoa_tsunami", "vector", "SHOA – áreas de inundación por tsunami (BCN-SIIT)", remoto=True)
def shoa_tsunami(ctx, nombre, insumo, url=URL_SHOA_TSUNAMI, **opciones):
    ruta = os.path.join(ctx.carpeta_insumos, f"{nombre}.gpkg")
    if os.path.exists(ruta):
        os.remove(ruta)
    n = consultar_capa(url, ctx.aoi_ll, ruta, nombre, log=ctx.log, cancelado=ctx.cancelado)
    ctx.log(f"  {n} polígonos de inundación SHOA")
    meta = _meta_oficial(nombre, insumo, "Áreas de inundación por tsunami (SHOA)",
                         "SHOA – Cartas de Inundación por Tsunami, publicadas por BCN-SIIT", url,
                         opciones, "amenaza")
    if n == 0:
        ctx.aviso("El SHOA no tiene carta de inundación por tsunami en el área: se usa solo el modelo.")
        return Capa(meta, ruta=None)
    return Capa(meta, ruta=ruta, capa=nombre)


# --------------------------------------------------------------------- SERNAGEOMIN
def descubrir_capas(base, carpetas, aoi_ll, tipo, log=None, cancelado=None):
    """Lista (url_capa, servicio, nombre_capa) de capas poligonales de peligro `tipo`
    en los servicios MapServer/FeatureServer de `carpetas` cuya extensión toca el AOI."""
    claves = PALABRAS[tipo]
    encontradas = []
    fallas = []
    for carpeta in carpetas:
        try:
            cat = http_json(_q(f"{base}/{carpeta}"), timeout=60, reintentos=2, log=log)
        except Exception as e:
            fallas.append(f"{carpeta}: {e}")
            continue
        for svc in cat.get("services", []):
            if cancelado and cancelado():
                raise InterruptedError("Cancelado por el usuario")
            if svc.get("type") not in ("MapServer", "FeatureServer"):
                continue
            nombre_svc = svc["name"]
            if any(x in _norm(nombre_svc) for x in EXCLUIR) and tipo != "remocion":
                continue
            url_svc = f"{base}/{nombre_svc}/{svc['type']}"
            try:
                info = http_json(_q(url_svc), timeout=45, reintentos=1, log=log)
            except Exception:
                continue
            ext = info.get("fullExtent") or info.get("initialExtent")
            if ext and not extension_intersecta(ext, aoi_ll):
                continue
            capas = info.get("layers")
            try:
                det = http_json(_q(url_svc + "/layers"), timeout=45, reintentos=1, log=log)
                capas = det.get("layers", capas)
            except Exception:
                pass
            for c in capas or []:
                nom = _norm(c.get("name"))
                if c.get("type", "Feature Layer") != "Feature Layer":
                    continue
                if c.get("geometryType", "esriGeometryPolygon") != "esriGeometryPolygon":
                    continue
                if any(x in nom for x in EXCLUIR):
                    continue
                if any(k in nom for k in claves) or (any(k in _norm(nombre_svc) for k in claves)
                                                     and "peligro" in nom):
                    encontradas.append((f"{url_svc}/{c['id']}", nombre_svc, c.get("name")))
    if fallas and len(fallas) == len(list(carpetas)):
        raise ConnectionError("servidor de SERNAGEOMIN no accesible (" + fallas[0][:160] + ")")
    return encontradas


@adaptador("sernageomin_peligros", "vector", "SERNAGEOMIN – mapas de peligro que cubren el área", remoto=True)
def sernageomin_peligros(ctx, nombre, insumo, tipo="remocion", base=URL_SERNAGEOMIN,
                         carpetas=CARPETAS_SERNAGEOMIN, **opciones):
    if tipo not in PALABRAS:
        raise ValueError(f"tipo debe ser uno de {sorted(PALABRAS)}")
    if isinstance(carpetas, str):
        carpetas = [c.strip() for c in carpetas.split(",") if c.strip()]
    ctx.log(f"  buscando capas de peligro '{tipo}' en SERNAGEOMIN…")
    capas = descubrir_capas(base, carpetas, ctx.aoi_ll, tipo, ctx.log, ctx.cancelado)
    ruta = os.path.join(ctx.carpeta_insumos, f"{nombre}.gpkg")
    if os.path.exists(ruta):
        os.remove(ruta)
    total = 0
    for url, svc, cap in capas:
        try:
            k = consultar_capa(url, ctx.aoi_ll, ruta, nombre,
                               extra={"rg_servicio": svc, "rg_capa": cap},
                               log=ctx.log, cancelado=ctx.cancelado)
            if k:
                ctx.log(f"  {svc} / {cap}: {k} polígonos")
            total += k
        except InterruptedError:
            raise
        except Exception as e:
            ctx.log(f"  {svc} / {cap}: omitida ({e})")
    meta = _meta_oficial(nombre, insumo, f"Peligro de {tipo} (SERNAGEOMIN)",
                         "SERNAGEOMIN – cartografía de peligros geológicos", base, opciones)
    meta.descripcion = "; ".join(sorted({f"{s}/{c}" for _, s, c in capas}))[:900]
    if total == 0:
        ctx.aviso(f"SERNAGEOMIN no tiene cartografía de peligro de {tipo} publicada en el área.")
        return Capa(meta, ruta=None)
    return Capa(meta, ruta=ruta, capa=nombre)


# --------------------------------------------------------------------- CONAF
@adaptador("conaf_usos", "vector", "CONAF – usos de la tierra / catastro vegetacional (IDE Minagri)", remoto=True)
def conaf_usos(ctx, nombre, insumo, url=URL_CONAF_USOS, capa=None, **opciones):
    if capa is None:
        polig = [c for c in http_json(_q(url + "/layers"), timeout=60, log=ctx.log).get("layers", [])
                 if c.get("geometryType") == "esriGeometryPolygon" and c.get("type") == "Feature Layer"]
        if not polig:
            raise RuntimeError(f"El servicio {url} no tiene capas poligonales consultables")
        # se toma la capa poligonal cuya extensión toca el área (la regional que corresponda)
        elegidas = [c for c in polig if not c.get("extent") or extension_intersecta(c["extent"], ctx.aoi_ll)]
        capa = (elegidas or polig)[0]["id"]
        ctx.log(f"  capa CONAF: {(elegidas or polig)[0]['name']}")
    op = {"fuente": "CONAF – Catastro de los Recursos Vegetacionales (IDE Minagri / CIREN)",
          "oficial": True, "confianza": "alta", "categoria": "vulnerabilidad", **opciones}
    return arcgis_rest(ctx, nombre, insumo, f"{url}/{capa}", **op)


# --------------------------------------------------------------------- SENAPRED
# Servicios ArcGIS públicos del Visor Chile Preparado (SENAPRED, 2024). SENAPRED advierte que
# el despliegue es referencial: se registra como oficial, con confianza media y esa salvedad.
URL_SENAPRED = "https://services5.arcgis.com/i7S5PSnIJAUcWvSE/arcgis/rest/services"
SENAPRED = {
    "senapred_tsunami_evacuacion": ("Amenaza_por_Tsunami_2024/FeatureServer/3",
                                    "Área de evacuación por tsunami (SENAPRED)", "amenaza"),
    "senapred_puntos_encuentro": ("Amenaza_por_Tsunami_2024/FeatureServer/0",
                                  "Puntos de encuentro por tsunami (SENAPRED)", "base"),
    "senapred_peligro_volcanico": ("AMENAZA_VOLC%C3%81NICA_2024/FeatureServer/2",
                                   "Peligro volcánico (SENAPRED)", "amenaza"),
    "senapred_volcanes": ("AMENAZA_VOLC%C3%81NICA_2024/FeatureServer/3",
                          "Volcanes activos (SENAPRED)", "amenaza"),
    "senapred_recurrencia_incendios": ("Amenaza_por_Incendio_Forestal_2024/FeatureServer/0",
                                       "Recurrencia de incendios forestales (SENAPRED)", "amenaza"),
}
NOTA_SENAPRED = ("Información oficial de SENAPRED publicada en el Visor Chile Preparado (servicios ArcGIS "
                 "públicos, 2024). SENAPRED indica que su despliegue es referencial y puede contener "
                 "diferencias con el fenómeno representado; se reproduce sin modificar sus atributos.")


def _senapred(clave):
    ruta_srv, titulo, categoria = SENAPRED[clave]

    def fn(ctx, nombre, insumo, base=URL_SENAPRED, margen_km=0, **opciones):
        """`margen_km`: busca también alrededor del área (volcanes, puntos de encuentro cercanos)."""
        url = f"{base.rstrip('/')}/{ruta_srv}"
        ruta = os.path.join(ctx.carpeta_insumos, f"{nombre}.gpkg")
        if os.path.exists(ruta):
            os.remove(ruta)
        w, s, e, n_ = ctx.aoi_ll
        dlat = float(margen_km) / 111.2
        dlon = dlat / max(math.cos(math.radians((s + n_) / 2)), 0.2)
        aoi = (w - dlon, s - dlat, e + dlon, n_ + dlat)
        n = consultar_capa(url, aoi, ruta, nombre, log=ctx.log, cancelado=ctx.cancelado)
        ctx.log(f"  {n} entidades de «{titulo}»")
        meta = _meta_oficial(nombre, insumo, titulo, "SENAPRED – Visor Chile Preparado", url,
                             {"fecha_dato": "2024", "confianza": "media",
                              "licencia": "Información pública de SENAPRED (sin licencia explícita; citar la fuente)",
                              "descripcion": NOTA_SENAPRED, **opciones}, categoria)
        if n == 0:
            return Capa(meta, ruta=None)
        return Capa(meta, ruta=ruta, capa=nombre)
    fn.__name__ = clave
    return adaptador(clave, "vector", f"SENAPRED – {titulo.split(' (')[0].lower()}", remoto=True)(fn)


for _clave in SENAPRED:
    globals()[_clave] = _senapred(_clave)
