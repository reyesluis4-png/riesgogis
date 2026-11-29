# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Recorte de la simulación de ciudad para estudiarlo en el Laboratorio Peatonal.

Toma una ventana (p. ej. una escalera crítica y sus accesos) y genera un escenario en
formato «laboratorio-peatonal/plan» (el que lee *Plano → Abrir escenario* del
Laboratorio):

- muros: bordes de los corredores caminables (calles, veredas, escaleras con su ancho);
- zonas lentas: escaleras (0,5 de la velocidad al subir) y calles empinadas (Tobler);
- orígenes: donde la gente ENTRA a la ventana según el modelo de ciudad (y los
  vecinos que salen de sus casas dentro de ella);
- destinos: donde SALE de la ventana o llega a la zona segura;
- flujos: un "tren" por minuto y por par origen→destino, que libera de forma pareja
  durante ese minuto a las personas que el modelo de ciudad hizo pasar por ahí;
- fondo: relieve sombreado y corredores, a escala.

Así el Laboratorio recibe la demanda exacta del modelo de ciudad y resuelve con
fuerzas sociales lo que el modelo de ciudad simplifica: cómo se forma y se mueve la
cola, quién cede el paso al juntarse dos corrientes, y cuánto pesa el ancho real."""
import base64
import uuid

import numpy as np
from osgeo import gdal, ogr

PALETA = ['#1f6fd1', '#e08a00', '#1a9e5c', '#c2357f', '#8a3fc7', '#0f9a9a', '#d62f2f', '#5b7a1a']


def _dentro(x, y, v):
    return (x >= v[0]) & (x <= v[2]) & (y >= v[1]) & (y <= v[3])


def _cruce(ax, ay, bx, by, v, hacia_b, margen=3.0):
    """Punto donde el tramo a→b cruza el borde de la ventana v, desplazado `margen` m
    hacia el interior. hacia_b=True si b está dentro."""
    ts = []
    dx, dy = bx - ax, by - ay
    for lim, p0, d in ((v[0], ax, dx), (v[2], ax, dx), (v[1], ay, dy), (v[3], ay, dy)):
        if abs(d) > 1e-9:
            t = (lim - p0) / d
            if 0 <= t <= 1:
                x, y = ax + t * dx, ay + t * dy
                if v[0] - 1e-6 <= x <= v[2] + 1e-6 and v[1] - 1e-6 <= y <= v[3] + 1e-6:
                    ts.append(t)
    t = (min(ts) if hacia_b else max(ts)) if ts else 0.5
    largo = max(np.hypot(dx, dy), 1e-6)
    t = t + (margen / largo if hacia_b else -margen / largo)
    t = min(max(t, 0.0), 1.0)
    return ax + t * dx, ay + t * dy


def _agrupar(puntos, radio=12.0):
    """Agrupa puntos cercanos; devuelve (centros, etiqueta de cada punto)."""
    centros, cuenta, etq = [], [], []
    for x, y in puntos:
        for i, (cx, cy) in enumerate(centros):
            if np.hypot(x - cx, y - cy) < radio:
                n = cuenta[i]
                centros[i] = ((cx * n + x) / (n + 1), (cy * n + y) / (n + 1))
                cuenta[i] += 1
                etq.append(i)
                break
        else:
            centros.append((x, y))
            cuenta.append(1)
            etq.append(len(centros) - 1)
    return centros, etq, cuenta


def ventana_de_via(red, nombre, e_ref=None, margen=45.0, max_lado=260.0):
    """Ventana que contiene los tramos de la vía `nombre` cercanos al tramo de referencia."""
    E2 = red.n_tramos
    sel = [e for e in range(E2) if red.nombre[e] == nombre] if nombre else []
    if e_ref is not None:
        rx = (red.x[red.u[e_ref]] + red.x[red.v[e_ref]]) / 2
        ry = (red.y[red.u[e_ref]] + red.y[red.v[e_ref]]) / 2
        sel = [e for e in sel if np.hypot(red.x[red.u[e]] - rx, red.y[red.u[e]] - ry) < 150] or [e_ref]
    if not sel:
        raise ValueError(f"No hay tramos llamados «{nombre}» en la red")
    xs = np.concatenate([red.x[red.u[sel]], red.x[red.v[sel]]])
    ys = np.concatenate([red.y[red.u[sel]], red.y[red.v[sel]]])
    cx, cy = (xs.min() + xs.max()) / 2, (ys.min() + ys.max()) / 2
    hx = min((xs.max() - xs.min()) / 2 + margen, max_lado / 2)
    hy = min((ys.max() - ys.min()) / 2 + margen, max_lado / 2)
    return (cx - hx, cy - hy, cx + hx, cy + hy)


def _corredores(red, v, margen=25.0):
    """Polígono caminable (unión de tramos con su ancho) recortado a la ventana ampliada."""
    caja = ogr.CreateGeometryFromWkt(
        f"POLYGON(({v[0]-margen} {v[1]-margen},{v[2]+margen} {v[1]-margen},{v[2]+margen} {v[3]+margen},"
        f"{v[0]-margen} {v[3]+margen},{v[0]-margen} {v[1]-margen}))")
    partes = ogr.Geometry(ogr.wkbMultiPolygon)
    escal = []
    lentas = []
    for e in range(red.n_tramos):
        ax, ay, bx, by = red.x[red.u[e]], red.y[red.u[e]], red.x[red.v[e]], red.y[red.v[e]]
        if not (_dentro(np.array([ax, bx]), np.array([ay, by]),
                        (v[0] - margen, v[1] - margen, v[2] + margen, v[3] + margen)).any()):
            continue
        ln = ogr.Geometry(ogr.wkbLineString)
        ln.AddPoint_2D(float(ax), float(ay))
        ln.AddPoint_2D(float(bx), float(by))
        b = ln.Buffer(float(red.ancho[e]) / 2, 2)
        partes.AddGeometry(b)
        # factor al subir (la evacuación va cuesta arriba)
        f_sub = min(red.factor[e], red.factor[e + red.n_tramos]) if red.tipo[e] != "steps" else 0.5
        if red.tipo[e] == "steps":
            escal.append(b)
        elif f_sub < 0.85:
            lentas.append((b, round(float(f_sub) * 20) / 20))
    ventana = ogr.CreateGeometryFromWkt(
        f"POLYGON(({v[0]} {v[1]},{v[2]} {v[1]},{v[2]} {v[3]},{v[0]} {v[3]},{v[0]} {v[1]}))")
    union = partes.UnionCascaded().Intersection(ventana)

    def fusionar(geoms):
        mp = ogr.Geometry(ogr.wkbMultiPolygon)
        for gg in geoms:
            mp.AddGeometry(gg)
        return mp.UnionCascaded().Intersection(ventana).Intersection(union) if geoms else None
    # escaleras: una zona por tramo continuo; calles empinadas: una zona por clase de pendiente
    escal_u = fusionar(escal)
    clases = {}
    for b, f in lentas:
        clases.setdefault(round(min(f, 0.8) * 10) / 10, []).append(b)
    lentas_u = [(fusionar(gs), f) for f, gs in sorted(clases.items())]
    return union, escal_u, lentas_u


def _poligonos(g):
    if g is None:
        return []
    n = g.GetGeometryName()
    if n == "POLYGON":
        return [g] if not g.IsEmpty() and g.GetGeometryRef(0) is not None else []
    if n in ("MULTIPOLYGON", "GEOMETRYCOLLECTION"):
        out = []
        for i in range(g.GetGeometryCount()):
            out += _poligonos(g.GetGeometryRef(i))
        return out
    return []


def _anillos(g):
    out = []
    if g is None:
        return out
    n = g.GetGeometryName()
    if n == "POLYGON":
        for i in range(g.GetGeometryCount()):
            pts = g.GetGeometryRef(i).GetPoints()
            if pts:
                out.append(np.array(pts)[:, :2])
    elif n in ("MULTIPOLYGON", "GEOMETRYCOLLECTION"):
        for i in range(g.GetGeometryCount()):
            out += _anillos(g.GetGeometryRef(i))
    return out


def _fondo_png(dem, g, v, corredor, escal, res=0.5):
    """Imagen de fondo (relieve + corredores + escaleras) codificada en base64."""
    w, h = int((v[2] - v[0]) / res), int((v[3] - v[1]) / res)
    gt = (v[0], res, 0, v[3], 0, -res)
    src = gdal.GetDriverByName("MEM").Create("", g.ancho, g.alto, 1, gdal.GDT_Float32)
    src.SetGeoTransform(g.geotransform)
    src.SetProjection(g.wkt)
    src.GetRasterBand(1).WriteArray(np.where(np.isfinite(dem), dem, -9999).astype("float32"))
    src.GetRasterBand(1).SetNoDataValue(-9999)
    dst = gdal.GetDriverByName("MEM").Create("", w, h, 1, gdal.GDT_Float32)
    dst.SetGeoTransform(gt)
    dst.SetProjection(g.wkt)
    dst.GetRasterBand(1).Fill(-9999)
    dst.GetRasterBand(1).SetNoDataValue(-9999)
    gdal.ReprojectImage(src, dst, None, None, gdal.GRA_Bilinear)
    z = dst.GetRasterBand(1).ReadAsArray().astype(float)
    mar = z <= -9000
    z[mar] = np.nan
    zz = np.where(np.isfinite(z), z, np.nanmin(z) if np.isfinite(z).any() else 0)
    gy, gx = np.gradient(zz, res)
    hs = np.clip(0.55 + 0.45 * (-gx * 0.7 + gy * 0.7) / np.sqrt(1 + gx ** 2 + gy ** 2), 0, 1)
    r = (200 + 45 * hs).astype(np.uint8)
    gch = (205 + 40 * hs).astype(np.uint8)
    b = (190 + 45 * hs).astype(np.uint8)
    # curvas cada 5 m
    with np.errstate(invalid="ignore"):
        k = np.floor(zz / 5)
        borde = (np.abs(np.diff(k, axis=0, prepend=k[:1])) + np.abs(np.diff(k, axis=1, prepend=k[:, :1]))) > 0
    for c, val in ((r, 150), (gch, 160), (b, 140)):
        c[borde] = val

    def masc(geoms):
        m = gdal.GetDriverByName("MEM").Create("", w, h, 1, gdal.GDT_Byte)
        m.SetGeoTransform(gt)
        ds = ogr.GetDriverByName("MEM") or ogr.GetDriverByName("Memory")
        vd = ds.CreateDataSource("")
        ly = vd.CreateLayer("x", None, ogr.wkbUnknown)
        for gg in geoms:
            f = ogr.Feature(ly.GetLayerDefn())
            f.SetGeometry(gg)
            ly.CreateFeature(f)
        gdal.RasterizeLayer(m, [1], ly, burn_values=[1])
        return m.GetRasterBand(1).ReadAsArray().astype(bool)
    mc = masc([corredor]) if corredor is not None else np.zeros((h, w), bool)
    me = masc(escal) if escal else np.zeros((h, w), bool)
    r[mc], gch[mc], b[mc] = 250, 250, 250
    r[me], gch[me], b[me] = 233, 213, 255
    r[mar], gch[mar], b[mar] = 158, 197, 230
    mem = gdal.GetDriverByName("MEM").Create("", w, h, 3, gdal.GDT_Byte)
    for i, c in enumerate((r, gch, b)):
        mem.GetRasterBand(i + 1).WriteArray(c)
    ruta = f"/vsimem/fondo_{uuid.uuid4().hex}.png"
    gdal.GetDriverByName("PNG").CreateCopy(ruta, mem)
    f = gdal.VSIFOpenL(ruta, "rb")
    gdal.VSIFSeekL(f, 0, 2)
    n = gdal.VSIFTellL(f)
    gdal.VSIFSeekL(f, 0, 0)
    data = gdal.VSIFReadL(1, n, f)
    gdal.VSIFCloseL(f)
    gdal.Unlink(ruta)
    return "data:image/png;base64," + base64.b64encode(data).decode("ascii"), w, h


def escenario(red, sim, origen, vdes, v, dem, g, titulo, nota=""):
    """Escenario del Laboratorio Peatonal para la ventana v=(xmin, ymin, xmax, ymax).
    Devuelve (dict JSON, resumen)."""
    ta, tt, te = sim["transiciones"]
    orden = np.lexsort((tt, ta))
    ta, tt, te = ta[orden], tt[orden], te[orden]
    ux, uy = red.x[red.u[te]], red.y[red.u[te]]
    vx, vy = red.x[red.v[te]], red.y[red.v[te]]
    du, dv = _dentro(ux, uy, v), _dentro(vx, vy, v)
    llegada, estado = sim["llegada"], sim["estado"]
    entradas, salidas = {}, {}
    inicio = np.r_[0, np.nonzero(np.diff(ta))[0] + 1]
    fin = np.r_[inicio[1:], len(ta)]
    for i0, i1 in zip(inicio, fin):
        a = int(ta[i0])
        ent = None
        for k in range(i0, i1):
            if ent is None:
                if du[k] and k == i0:                      # vive dentro de la ventana
                    ent = (tt[k], ux[k], uy[k], "vecinos")
                elif dv[k] and not du[k]:
                    x, y = _cruce(ux[k], uy[k], vx[k], vy[k], v, True)
                    ent = (tt[k], x, y, "borde")
                if ent is not None:
                    entradas[a] = ent
            elif du[k] and not dv[k]:
                x, y = _cruce(ux[k], uy[k], vx[k], vy[k], v, False)
                salidas[a] = (tt[k], x, y)
                break
        if a in entradas and a not in salidas and estado[a] == 2 and dv[i1 - 1]:      # llegó a salvo dentro
            salidas[a] = (llegada[a], vx[i1 - 1], vy[i1 - 1])
    if not entradas:
        raise RuntimeError("Nadie pasa por la ventana elegida en la simulación de ciudad")
    ids = sorted(entradas)
    c_ent, e_ent, n_ent = _agrupar([(entradas[a][1], entradas[a][2]) for a in ids])
    con_sal = [a for a in ids if a in salidas]
    c_sal, e_sal, n_sal = _agrupar([(salidas[a][1], salidas[a][2]) for a in con_sal]) if con_sal else ([], [], [])
    sal_de = {a: e_sal[i] for i, a in enumerate(con_sal)}
    # sin salida registrada (aún caminando o alcanzados): el destino más usado desde su origen
    favorito = {}
    for i, a in enumerate(ids):
        if a in sal_de:
            favorito.setdefault(e_ent[i], []).append(sal_de[a])
    if not c_sal:
        raise RuntimeError("Nadie sale de la ventana: amplíela hacia la zona segura")
    grupos = {}
    for i, a in enumerate(ids):
        o = e_ent[i]
        d = sal_de.get(a)
        if d is None:
            lst = favorito.get(o)
            d = max(set(lst), key=lst.count) if lst else int(np.argmax(n_sal))
        m = int(entradas[a][0] // 60)
        grupos.setdefault((o, d, m), []).append(a)
    loc = lambda x, y: {"x": round(float(x - v[0]), 2), "y": round(float(y - v[1]), 2)}   # noqa: E731
    entr = [dict(loc(x, y), id=f"O{i + 1}", level=1) for i, (x, y) in enumerate(c_ent)]
    dest = [dict(loc(x, y), id=f"D{i + 1}", level=1) for i, (x, y) in enumerate(c_sal)]
    flows = []
    for (o, d, m), ags in sorted(grupos.items(), key=lambda kv: (kv[0][2], kv[0][0], kv[0][1])):
        vv = vdes[ags]
        flows.append(dict(id=f"F{len(flows) + 1}", name=f"min {m:02d}–{m + 1:02d} · O{o + 1}→D{d + 1}",
                          color=PALETA[o % len(PALETA)], origins=[f"O{o + 1}"], destinations=[f"D{d + 1}"],
                          perTrain=len(ags), firstAt=m * 60, headway=0, trains=1, unload=60,
                          speedMean=round(float(vv.mean()), 2),
                          speedSd=round(float(vv.std()), 2) if len(vv) > 1 else 0.2,
                          groupFrac=0.3, pmrFrac=0))
    # geometría
    union, escal, lentas = _corredores(red, v)
    walls = []
    for ring in _anillos(union):
        for p, q in zip(ring[:-1], ring[1:]):
            if np.hypot(*(q - p)) > 0.05:
                walls.append({"a": loc(*p), "b": loc(*q), "level": 1, "t": 0.2})
    zones = []

    def agregar(geo, factor):
        for parte in _poligonos(geo):
            ext = np.array(parte.GetGeometryRef(0).GetPoints())[:, :2]
            if parte.GetArea() < 4 or len(ext) < 4:
                continue
            zones.append({"id": f"Z{len(zones) + 1}", "level": 1, "type": "slow", "factor": factor,
                          "points": [loc(*p) for p in ext[:-1]]})
    agregar(escal, 0.5)
    for geo, f in lentas:
        agregar(geo, f)
    src, w, h = _fondo_png(dem, g, v, union, [escal] if escal is not None else [])
    fondo = {"src": src, "w": w, "h": h, "x0": 0.0, "y0": 0.0, "scale": 0.5, "opacity": 0.75}
    esc = {"format": "laboratorio-peatonal/plan", "version": 1,
           "note": (f"{titulo}. Generado por RiesgoGIS a partir de la simulación de evacuación de ciudad: "
                    f"los flujos son las personas que el modelo de ciudad hizo entrar a esta ventana cada "
                    f"minuto (t = 0 es el sismo). Escaleras como zonas lentas (0,5). {nota}").strip(),
           "levels": [{"id": 1, "name": titulo, "z": 0}], "current": 1, "cadOrigin": None,
           "walls": walls, "bgLines": [], "images": {"1": fondo}, "links": [], "zones": zones,
           "obstacles": [], "entrances": entr, "destinations": dest, "flows": flows}
    dur = np.array([salidas[a][0] - entradas[a][0] for a in ids if a in salidas])
    resumen = dict(personas=len(ids),
                   tiempo_medio_s=round(float(dur.mean()), 1) if len(dur) else None,
                   tiempo_p90_s=round(float(np.percentile(dur, 90)), 1) if len(dur) else None, origenes=len(entr), destinos=len(dest), flujos=len(flows),
                   muros=len(walls), zonas=len(zones),
                   ventana_m=[round(v[2] - v[0]), round(v[3] - v[1])],
                   por_origen={f"O{i + 1}": int(n) for i, n in enumerate(n_ent)},
                   por_destino={f"D{i + 1}": int(n) for i, n in enumerate(n_sal)})
    return esc, resumen
