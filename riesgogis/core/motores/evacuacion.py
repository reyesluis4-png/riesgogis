# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Motor: evacuación peatonal ante tsunami a escala de barrio, con animación.

Población por manzana (Censo 2024, INE) dentro de la zona inundable (carta SHOA),
red peatonal de OSM con pendiente y escaleras, zona segura por cota y fuera de la
carta, y avance ilustrativo del agua desde la costa entre la llegada de la primera
ola y la extensión máxima. Resultado animable con el Controlador Temporal: personas
caminando, agua avanzando, congestión por tramo."""
from datetime import datetime, timedelta

import numpy as np
from osgeo import gdal, ogr, osr

from . import Motor, registrar
from ..contexto import Insumo
from ..evacuacion import Red, simular
from ..grilla import proximidad_m, rasterizar
from ..modelo import Parametro, Resultado
from .tsunami import _conectadas

T0 = datetime(2000, 1, 1)          # instante del sismo en las capas temporales (00:00)
ESTADOS = {0: "en casa", 1: "evacuando", 2: "a salvo", 3: "alcanzado"}
# Nivel de servicio peatonal (Fruin, vías): personas/m²
FRUIN = ((0.31, "A"), (0.43, "B"), (0.72, "C"), (1.08, "D"), (2.17, "E"), (1e9, "F"))


def nivel_fruin(d):
    for lim, n in FRUIN:
        if d < lim:
            return n
    return "F"


def _srs(epsg=None, wkt=None):
    s = osr.SpatialReference()
    if wkt:
        s.ImportFromWkt(wkt)
    else:
        s.ImportFromEPSG(int(epsg))
    s.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return s


def _mem_vector():
    """Fuente vectorial en memoria (driver MEM desde GDAL 3.11; Memory antes)."""
    drv = ogr.GetDriverByName("MEM")
    if drv is None or not drv.GetMetadataItem("DCAP_VECTOR"):
        drv = ogr.GetDriverByName("Memory")
    return drv.CreateDataSource("")


def _abrir(capa):
    ds = ogr.Open(capa.ruta)
    if ds is None:
        raise ValueError(f"No se pudo abrir {capa.ruta}")
    lyr = ds.GetLayerByName(capa.capa) if capa.capa else ds.GetLayer(0)
    return ds, lyr


def _transformador(lyr, g):
    src = lyr.GetSpatialRef()
    if src is None:
        src = _srs(4326)
    src = src.Clone()
    src.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return osr.CoordinateTransformation(src, _srs(g.epsg))


def muestrear(arr, g, x, y):
    """Valor bilineal de la grilla en (x, y); NaN fuera."""
    c = (np.asarray(x) - g.x0) / g.res - 0.5
    r = (g.y1 - np.asarray(y)) / g.res - 0.5
    c0 = np.clip(np.floor(c).astype(int), 0, g.ancho - 2)
    r0 = np.clip(np.floor(r).astype(int), 0, g.alto - 2)
    fc, fr = np.clip(c - c0, 0, 1), np.clip(r - r0, 0, 1)
    a = arr
    v = (a[r0, c0] * (1 - fc) * (1 - fr) + a[r0, c0 + 1] * fc * (1 - fr) +
         a[r0 + 1, c0] * (1 - fc) * fr + a[r0 + 1, c0 + 1] * fc * fr)
    # donde la bilineal toca NaN se usa la celda más cercana
    rn = np.clip(np.round(r).astype(int), 0, g.alto - 1)
    cn = np.clip(np.round(c).astype(int), 0, g.ancho - 1)
    return np.where(np.isfinite(v), v, a[rn, cn])


def _celda(g, x, y):
    c = np.clip(((np.asarray(x) - g.x0) / g.res).astype(int), 0, g.ancho - 1)
    r = np.clip(((g.y1 - np.asarray(y)) / g.res).astype(int), 0, g.alto - 1)
    return r, c


def _leer_red(capa, g):
    ds, lyr = _abrir(capa)
    ct = _transformador(lyr, g)
    nombres = [lyr.GetLayerDefn().GetFieldDefn(i).GetName().lower()
               for i in range(lyr.GetLayerDefn().GetFieldCount())]

    def campo(f, *op):
        for o in op:
            if o in nombres:
                return f.GetField(nombres.index(o))
        return None
    lineas = []
    for f in lyr:
        geo = f.GetGeometryRef()
        if geo is None:
            continue
        geo = geo.Clone()
        geo.Transform(ct)
        partes = [geo.GetGeometryRef(i) for i in range(geo.GetGeometryCount())] \
            if geo.GetGeometryCount() else [geo]
        tipo = campo(f, "tipo", "highway", "clase")
        ancho = campo(f, "ancho", "width")
        try:
            ancho = float(ancho) if ancho not in (None, "") else None
        except ValueError:
            ancho = None
        nombre = campo(f, "nombre", "name") or ""
        for p in partes:
            pts = np.array(p.GetPoints() or [])[:, :2] if p.GetPointCount() else None
            if pts is not None and len(pts) >= 2:
                lineas.append((pts, tipo, ancho, nombre))
    enc = []
    if capa.ruta and ds.GetLayerByName("encuentro") is not None:
        le = ds.GetLayerByName("encuentro")
        ct2 = _transformador(le, g)
        for f in le:
            p = f.GetGeometryRef().Clone()
            p.Transform(ct2)
            enc.append((p.GetX(), p.GetY(), f.GetField("nombre") or ""))
    return lineas, enc


def _manzanas(capa, g, campo_pob, campos_extra):
    """Manzanas en la grilla: (registros, raster de índice, geometrías en la grilla)."""
    ds, lyr = _abrir(capa)
    ct = _transformador(lyr, g)
    defn = lyr.GetLayerDefn()
    nombres = [defn.GetFieldDefn(i).GetName() for i in range(defn.GetFieldCount())]
    low = [n.lower() for n in nombres]
    if campo_pob.lower() not in low:
        raise ValueError(f"La capa de manzanas no tiene el campo de población «{campo_pob}». "
                         f"Campos: {', '.join(nombres[:20])}")
    i_pob = low.index(campo_pob.lower())
    mem = _mem_vector()
    ml = mem.CreateLayer("m", _srs(g.epsg), ogr.wkbMultiPolygon)
    ml.CreateField(ogr.FieldDefn("rid", ogr.OFTInteger))
    regs = []
    for f in lyr:
        geo = f.GetGeometryRef()
        if geo is None:
            continue
        geo = geo.Clone()
        geo.Transform(ct)
        mn, mx, my0, my1 = geo.GetEnvelope()
        if mx < g.x0 or mn > g.x0 + g.ancho * g.res or my1 < g.y1 - g.alto * g.res or my0 > g.y1:
            continue
        pob = f.GetField(i_pob) or 0
        extra = {}
        for c in campos_extra:
            extra[c] = f.GetField(low.index(c)) if c in low else None
        cod = None
        for c in ("cod_manzana", "manzent", "id_manzana", "manzana"):
            if c in low:
                cod = f.GetField(low.index(c))
                break
        regs.append(dict(cod=str(cod if cod is not None else f.GetFID()), pob=float(pob), geom=geo, **extra))
        nf = ogr.Feature(ml.GetLayerDefn())
        nf.SetField("rid", len(regs))
        nf.SetGeometry(geo)
        ml.CreateFeature(nf)
    rd = gdal.GetDriverByName("MEM").Create("", g.ancho, g.alto, 1, gdal.GDT_Int32)
    rd.SetGeoTransform(g.geotransform)
    rd.SetProjection(g.wkt)
    gdal.RasterizeLayer(rd, [1], ml, options=["ATTRIBUTE=rid"])
    idx = rd.GetRasterBand(1).ReadAsArray() - 1          # -1 = sin manzana
    return regs, idx


@registrar
class EvacuacionTsunami(Motor):
    id = "evacuacion_tsunami"
    titulo = "Evacuación peatonal ante tsunami (animación)"
    naturaleza = "simulacion"
    referencias = [
        'Tobler, W. (1993). Three presentations on geographical analysis and modeling. NCGIA Technical Report 93-1 (velocidad de caminata según pendiente).',
        'Población por manzana del Censo 2024 (INE); zona inundable de la Carta de Inundación por Tsunami del SHOA; red peatonal de OpenStreetMap.',
        'El avance del agua es ilustrativo, no una modelación hidrodinámica.',
    ]
    grupo = "Tsunamis"
    descripcion = ("Simula la evacuación a pie de la población de cada manzana que está en la zona "
                   "inundable: red de calles, veredas y escaleras con su pendiente, congestión por "
                   "tramo, demora de reacción y avance del agua. Entrega capas animables (personas, "
                   "agua, congestión), el porcentaje a salvo por manzana, los tramos críticos y los "
                   "flujos por minuto para estudiar un punto en el Laboratorio Peatonal.")
    insumos = [
        Insumo("dem", "Modelo digital de elevación", "base", "raster", "copernicus_dem"),
        Insumo("inundacion", "Carta de inundación por tsunami", "amenaza", "vector", "shoa_tsunami",
               requerido=False, tolerante=True,
               ayuda="Vacío = cartas SHOA (BCN). Sin carta se usa el terreno bajo la cota segura conectado al mar."),
        Insumo("manzanas", "Manzanas con población (Censo 2024, INE)", "exposicion", "vector", None,
               ayuda="Capa de manzanas con el campo de población (n_per en la cartografía del Censo 2024 "
                     "del INE, archivo geoparquet). Requerido."),
        Insumo("red", "Red peatonal (calles, veredas, escaleras)", "base", "vector", "osm_red",
               ayuda="Vacío = OpenStreetMap (incluye puntos de encuentro). Una capa propia de líneas "
                     "puede traer los campos tipo (highway), ancho y nombre."),
    ]
    parametros = [
        Parametro("llegada_agua_min", "Llegada de la primera ola a la costa (min después del sismo)",
                  "float", 10.0, 1, 120,
                  "Carvajal y Gubler (PUCV/CIGIDEN) estiman ~10 min para un sismo frente a Valparaíso."),
        Parametro("inundacion_maxima_min", "Agua en su máxima extensión (min después del sismo)",
                  "float", 20.0, 1, 180, "Avance ilustrativo desde la costa hasta el límite de la carta."),
        Parametro("demora_sismo_min", "Demora mínima: duración del sismo (min)", "float", 2.0, 0, 30),
        Parametro("reaccion_media_min", "Reacción media adicional (min, distribución de Rayleigh)",
                  "float", 3.0, 0, 60),
        Parametro("zona_evacuar", "Quién evacúa: 0 = solo la zona inundable de la carta, "
                  "1 = todo bajo la cota segura (como ordena SENAPRED)", "int", 1, 0, 1),
        Parametro("reruteo", "Recalcular rutas cada minuto según la congestión", "bool", True),
        Parametro("cota_segura_m", "Cota de la zona segura (m s.n.m.)", "float", 30.0, 1, 200),
        Parametro("destino", "Destino: 0 = zona segura más cercana, 1 = puntos de encuentro", "int", 0, 0, 1),
        Parametro("velocidad_media", "Velocidad de caminata en plano (m/s)", "float", 1.34, 0.3, 3),
        Parametro("velocidad_desv", "Desviación de la velocidad (m/s)", "float", 0.26, 0, 1),
        Parametro("factor_mayores", "Factor de velocidad de personas de 60+ años", "float", 0.7, 0.1, 1),
        Parametro("campo_poblacion", "Campo de población de las manzanas", "str", "n_per"),
        Parametro("factor_poblacion", "Multiplicador de población (escenario diurno, turistas…)",
                  "float", 1.0, 0.01, 50),
        Parametro("duracion_min", "Duración simulada (min)", "float", 30.0, 5, 180),
        Parametro("paso_animacion_s", "Intervalo de la animación (s)", "int", 30, 5, 300),
        Parametro("via_laboratorio", "Vía para el escenario del Laboratorio Peatonal (vacío = la más "
                  "congestionada; «ninguna» = no generar)", "str", ""),
        Parametro("semilla", "Semilla aleatoria (repetibilidad)", "int", 1, 0, 1000000),
    ]

    # ------------------------------------------------------------------ cálculo
    def ejecutar(self, ctx, salida):
        g = ctx.grilla
        P = {**self.parametros_por_defecto(), **ctx.params}
        rng = np.random.default_rng(int(P["semilla"]))
        avisos = []
        if g.res > 10:
            avisos.append(f"Resolución de {g.res:g} m: para un barrio se recomienda 5 m (parámetro avanzado "
                          "«Resolución de análisis»).")
        dem = ctx.obtener("dem").datos
        mar = ~np.isfinite(dem)
        ctx.progreso(10)
        # ---- zona inundable y avance del agua
        cap_in = ctx.obtener_opcional("inundacion")
        if cap_in is not None:
            inund = rasterizar(cap_in.ruta, g, cap_in.capa, todo_tocado=False) & ~mar
            fuente_inund = "carta SHOA"
        else:
            with np.errstate(invalid="ignore"):
                inund = _conectadas(dem <= P["cota_segura_m"], mar) if mar.any() else np.zeros(g.forma, bool)
            fuente_inund = f"terreno bajo {P['cota_segura_m']:g} m conectado al mar (sin carta oficial)"
            avisos.append("Sin carta de inundación oficial: la zona inundable es el terreno bajo la cota segura.")
        if not inund.any():
            raise RuntimeError("No hay zona inundable en el área: amplíe el área hacia la costa.")
        costa = mar if mar.any() else ~inund
        d = proximidad_m(costa, g)
        dmax = float(np.nanpercentile(d[inund], 98)) or 1.0
        t1, t2 = P["llegada_agua_min"] * 60, max(P["inundacion_maxima_min"], P["llegada_agua_min"]) * 60
        t_agua = np.full(g.forma, np.inf)
        t_agua[inund] = t1 + (t2 - t1) * np.clip(d[inund] / dmax, 0, 1)
        t_agua[mar] = t1
        with np.errstate(invalid="ignore"):
            seguro_ras = (dem >= P["cota_segura_m"]) & ~inund & ~mar
            if int(P["zona_evacuar"]) == 1 and mar.any():
                evacuar = (_conectadas((dem < P["cota_segura_m"]) & ~mar, mar) | inund) & ~mar
            else:
                evacuar = inund
        ctx.progreso(20)
        # ---- red peatonal
        lineas, encuentro = _leer_red(ctx.obtener("red"), g)
        red = Red(lineas, lambda x, y: muestrear(dem, g, x, y))
        ctx.log(f"Red peatonal: {red.n_nodos} nodos, {red.n_tramos} tramos "
                f"({int((red.tipo[:red.n_tramos] == 'steps').sum())} de escaleras)")
        r, c = _celda(g, red.x, red.y)
        dentro = (red.x >= g.x0) & (red.x < g.x0 + g.ancho * g.res) & \
                 (red.y <= g.y1) & (red.y > g.y1 - g.alto * g.res)
        seguro_nodo = seguro_ras[r, c] & dentro & red.principal
        destino_txt = f"zona segura (≥ {P['cota_segura_m']:g} m y fuera de la zona inundable)"
        if int(P["destino"]) == 1:
            if encuentro:
                ex = np.array([e[0] for e in encuentro])
                ey = np.array([e[1] for e in encuentro])
                n_enc, dist_enc = red.mas_cercano(ex, ey)
                ok = (dist_enc < 60) & ~inund[_celda(g, ex, ey)]
                seguro_nodo = np.zeros(red.n_nodos, bool)
                seguro_nodo[n_enc[ok]] = True
                destino_txt = f"{int(ok.sum())} puntos de encuentro fuera de la zona inundable"
            else:
                avisos.append("No hay puntos de encuentro en la red: se usa la zona segura más cercana.")
        if not seguro_nodo.any():
            raise RuntimeError("Ningún punto de la red llega a la zona segura: amplíe el área hacia los cerros.")
        t_libre, sig = red.rutas_a_seguro(seguro_nodo)
        ctx.progreso(30)
        # ---- población en la zona inundable
        regs, idx = _manzanas(ctx.obtener("manzanas"), g, P["campo_poblacion"],
                              ("n_edad_60_mas", "n_dificultad_mover"))
        en_zona = (idx >= 0) & evacuar
        celdas_tot = np.bincount(idx[idx >= 0], minlength=len(regs))
        celdas_zona = np.bincount(idx[en_zona], minlength=len(regs))
        ox, oy, mz, lento = [], [], [], []
        for k, m in enumerate(regs):
            m["frac_zona"] = celdas_zona[k] / celdas_tot[k] if celdas_tot[k] else 0.0
            if celdas_tot[k] == 0:                      # manzana menor que una celda
                cen = m["geom"].Centroid()
                rr, cc = _celda(g, cen.GetX(), cen.GetY())
                m["frac_zona"] = float(evacuar[rr, cc])
            esperado = m["pob"] * m["frac_zona"] * P["factor_poblacion"]
            n = int(np.floor(esperado) + (rng.random() < esperado % 1))
            m["personas"] = n
            if n == 0:
                continue
            cel = np.argwhere((idx == k) & evacuar)
            if len(cel) == 0:
                cen = m["geom"].Centroid()
                px = np.full(n, cen.GetX())
                py = np.full(n, cen.GetY())
            else:
                sel = cel[rng.integers(0, len(cel), n)]
                px = g.x0 + (sel[:, 1] + rng.random(n)) * g.res
                py = g.y1 - (sel[:, 0] + rng.random(n)) * g.res
            ox.append(px)
            oy.append(py)
            mz += [k] * n
            p60 = (m.get("n_edad_60_mas") or 0) / m["pob"] if m["pob"] else 0
            lento.append(rng.random(n) < min(max(p60, 0), 1))
        if not mz:
            raise RuntimeError("No hay población censada dentro de la zona a evacuar del área.")
        ox, oy = np.concatenate(ox), np.concatenate(oy)
        mz, lento = np.array(mz), np.concatenate(lento)
        n = len(mz)
        origen, d_red = red.mas_cercano(ox, oy)
        ctx.log(f"{n} personas en {len(set(mz.tolist()))} manzanas de la zona a evacuar "
                f"(distancia media a la red {d_red.mean():.0f} m)")
        vdes = np.clip(rng.normal(P["velocidad_media"], P["velocidad_desv"], n), 0.5, 2.2)
        vdes[lento] *= P["factor_mayores"]
        sigma = P["reaccion_media_min"] * 60 / np.sqrt(np.pi / 2)
        salida_s = P["demora_sismo_min"] * 60 + (rng.rayleigh(sigma, n) if sigma > 0 else 0)
        # caminar desde la casa hasta la red: se suma a la demora
        salida_s = salida_s + d_red / vdes
        ctx.progreso(35)

        def t_agua_xy(x, y):
            rr, cc = _celda(g, x, y)
            return t_agua[rr, cc]
        sim = simular(red, origen, salida_s, vdes, seguro_nodo, sig, t_agua_xy,
                      duracion_s=P["duracion_min"] * 60, dt=2.0, paso_foto_s=int(P["paso_animacion_s"]),
                      reruteo_s=60 if P["reruteo"] else 0, semilla=int(P["semilla"]),
                      cancelado=ctx.cancelado,
                      progreso=lambda f: ctx.progreso(35 + 45 * min(f, 1)))
        ctx.progreso(80)
        self._salidas(ctx, salida, P, red, sim, regs, mz, salida_s, dem, inund, seguro_ras, t_agua,
                      encuentro, avisos)
        self._fuera_agua = int((((sim["estado"] == 0) | (sim["estado"] == 1)) &
                                ~np.isfinite(t_agua_xy(sim["fotos"][-1][1], sim["fotos"][-1][2]))).sum())
        self._lab = None
        if str(P["via_laboratorio"]).strip().lower() != "ninguna" and self._e_top:
            try:
                self._lab = self._laboratorio(ctx, salida, P, red, sim, origen, vdes, dem)
            except Exception as e:                       # el escenario es un extra: no detiene el análisis
                avisos.append(f"No se generó el escenario del Laboratorio Peatonal: {e}")
        zona_txt = ("bajo la cota segura y en la carta de inundación" if int(P["zona_evacuar"]) == 1
                    else "en la carta de inundación")
        return self._reporte(ctx, P, red, sim, regs, mz, salida_s, fuente_inund, destino_txt, avisos, zona_txt)

    # ------------------------------------------------------------------ salidas
    def _salidas(self, ctx, salida, P, red, sim, regs, mz, salida_s, dem, inund, seguro, t_agua,
                 encuentro, avisos):
        g = ctx.grilla
        salida.raster("dem", dem, "Elevación", "m", "elevacion", categoria="base")
        zs = np.where(seguro, 1, 0).astype("uint8")
        salida.raster("zona_segura", zs, f"Zona segura (≥ {P['cota_segura_m']:g} m)", "", "zona_segura",
                      "uint8", 0)
        # agua: polígonos por minuto de llegada (aparecen y quedan)
        minuto = np.where(np.isfinite(t_agua) & inund, np.ceil(t_agua / 60), 0).astype("int32")
        reg_agua = []
        mem = gdal.GetDriverByName("MEM").Create("", g.ancho, g.alto, 1, gdal.GDT_Int32)
        mem.SetGeoTransform(g.geotransform)
        mem.SetProjection(g.wkt)
        mem.GetRasterBand(1).WriteArray(minuto)
        vds = _mem_vector()
        vl = vds.CreateLayer("a", _srs(g.epsg), ogr.wkbPolygon)
        vl.CreateField(ogr.FieldDefn("minuto", ogr.OFTInteger))
        gdal.Polygonize(mem.GetRasterBand(1), mem.GetRasterBand(1), vl, 0)
        for f in vl:
            mi = f.GetField("minuto")
            reg_agua.append(dict(minuto=int(mi), hora=T0 + timedelta(minutes=int(mi)),
                                 geometria=f.GetGeometryRef().Clone()))
        if reg_agua:
            salida.vector("agua_avance", reg_agua, "Avance del agua (ilustrativo)", ogr.wkbPolygon,
                          descripcion="Minuto en que el agua llega a cada sector, interpolado por distancia "
                                      "a la costa entre la primera ola y la extensión máxima de la carta")
        # personas: una entidad por persona y foto
        recs = []
        # +1 s: el filtro temporal de QGIS 4 compara texto y un instante justo en el borde del
        # cuadro siguiente se colaría (dos fotos a la vez)
        for t, px, py, est in sim["fotos"]:
            hora = T0 + timedelta(seconds=round(float(t)) + 1)
            for i in range(len(mz)):
                p = ogr.Geometry(ogr.wkbPoint)
                p.AddPoint_2D(float(px[i]), float(py[i]))
                recs.append(dict(persona=i, manzana=regs[mz[i]]["cod"], estado=ESTADOS[int(est[i])],
                                 minuto=round(t / 60, 2), hora=hora, geometria=p))
        salida.vector("personas", recs, "Personas evacuando", ogr.wkbPoint,
                      descripcion=f"Posición cada {int(P['paso_animacion_s'])} s; 00:00 = sismo")
        # manzanas
        rec_m = []
        lleg = sim["llegada"]
        est = sim["estado"]
        for k, m in enumerate(regs):
            sel = mz == k
            nk = int(sel.sum())
            a_salvo = int((est[sel] == 2).sum())
            tl = lleg[sel & (est == 2)] / 60
            rec_m.append(dict(cod_manzana=m["cod"], poblacion=m["pob"], en_zona=nk,
                              a_salvo=a_salvo, alcanzados=int((est[sel] == 3).sum()),
                              pct_a_salvo=round(100 * a_salvo / nk, 1) if nk else None,
                              t50_min=round(float(np.median(tl)), 1) if len(tl) else None,
                              t90_min=round(float(np.percentile(tl, 90)), 1) if len(tl) else None,
                              geometria=m["geom"]))
        salida.vector("manzanas", rec_m, "Manzanas: % a salvo antes del agua", ogr.wkbMultiPolygon,
                      categoria="exposicion")
        # tramos
        E2 = red.n_tramos
        paso = sim["paso_por"][:E2] + sim["paso_por"][E2:]
        dmax = sim["dens_max"][:E2]
        rec_t, rec_tm = [], []
        usados = np.nonzero(paso > 0)[0]
        geo_t = {}
        for e in usados:
            ln = ogr.Geometry(ogr.wkbLineString)
            ln.AddPoint_2D(float(red.x[red.u[e]]), float(red.y[red.u[e]]))
            ln.AddPoint_2D(float(red.x[red.v[e]]), float(red.y[red.v[e]]))
            geo_t[e] = ln
            rec_t.append(dict(tipo=str(red.tipo[e]), nombre=red.nombre[e], ancho_m=float(red.ancho[e]),
                              personas=int(paso[e]), densidad_max=round(float(dmax[e]), 2),
                              nivel=nivel_fruin(dmax[e]), geometria=ln))
        if rec_t:
            salida.vector("tramos", rec_t, "Tramos usados: personas y congestión máxima")
        for t, dens in sim["dens_min"]:
            dd = dens[:E2]
            for e in np.nonzero(dd >= 0.31)[0]:
                if e in geo_t:
                    rec_tm.append(dict(minuto=int(round(t / 60)), hora=T0 + timedelta(seconds=round(t / 60) * 60 + 1),
                                       densidad=round(float(dd[e]), 2), nivel=nivel_fruin(dd[e]),
                                       geometria=geo_t[e].Clone()))
        if rec_tm:
            salida.vector("congestion", rec_tm, "Congestión por minuto (nivel de servicio Fruin C–F)")
        if encuentro:
            rec_e = []
            for x, y, nom in encuentro:
                p = ogr.Geometry(ogr.wkbPoint)
                p.AddPoint_2D(x, y)
                rec_e.append(dict(nombre=nom, geometria=p))
            salida.vector("encuentro", rec_e, "Puntos de encuentro (OSM / SENAPRED)", ogr.wkbPoint,
                          categoria="base")
        # flujos por minuto en los tramos más cargados (para el Laboratorio Peatonal)
        import csv
        import os
        top = usados[np.argsort(-paso[usados])][:8]
        ruta = os.path.join(ctx.carpeta, "flujos_laboratorio_peatonal.csv")
        with open(ruta, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["tramo", "nombre", "tipo", "minuto", "personas_entran", "x", "y"])
            for e in top:
                ent = [m[e] + m[e + E2] for _, m in sim.get("entradas_min", [])]
                for mi, v in enumerate(ent):
                    if v:
                        w.writerow([int(e), red.nombre[e], red.tipo[e], mi + 1, int(v),
                                    round(float(red.x[red.u[e]]), 1), round(float(red.y[red.u[e]]), 1)])
        self._top, vistos, self._e_top = [], set(), {}
        for e in usados[np.argsort(-dmax[usados])]:
            clave = (red.nombre[e] or f"via {int(red.via_id[e % red.n_tramos])}", str(red.tipo[e]))
            if red.nombre[e] and red.nombre[e] not in self._e_top:
                self._e_top[red.nombre[e]] = int(e)
            if clave in vistos or len(self._top) == 6:
                continue
            vistos.add(clave)
            self._top.append((red.nombre[e] or "(sin nombre)", str(red.tipo[e]), int(paso[e]), float(dmax[e])))

    def _laboratorio(self, ctx, salida, P, red, sim, origen, vdes, dem):
        """Escenario del Laboratorio Peatonal alrededor de la vía elegida."""
        import json
        import os
        import re
        from ..laboratorio import escenario, ventana_de_via
        g = ctx.grilla
        nombre = str(P["via_laboratorio"]).strip()
        if not nombre:
            nombre = next(iter(self._e_top))
        e_ref = self._e_top.get(nombre)
        if e_ref is None:
            cand = [n for n in self._e_top if n.lower() == nombre.lower()]
            if not cand:
                raise ValueError(f"«{nombre}» no está entre las vías usadas en la evacuación")
            nombre = cand[0]
            e_ref = self._e_top[nombre]
        v = ventana_de_via(red, nombre, e_ref)
        esc, res = escenario(red, sim, origen, vdes, v, dem, g, f"{nombre} (evacuación por tsunami)",
                             nota=f"Reacción media {P['reaccion_media_min']:g} min; multiplicador de población "
                                  f"{P['factor_poblacion']:g}.")
        slug = re.sub(r"[^a-z0-9]+", "_", nombre.lower().encode("ascii", "ignore").decode()).strip("_") or "via"
        ruta = os.path.join(ctx.carpeta, f"laboratorio_{slug}.json")
        with open(ruta, "w", encoding="utf-8") as fh:
            json.dump(esc, fh, ensure_ascii=False)
        caja = ogr.CreateGeometryFromWkt(f"POLYGON(({v[0]} {v[1]},{v[2]} {v[1]},{v[2]} {v[3]},{v[0]} {v[3]},{v[0]} {v[1]}))")
        salida.vector("ventana_laboratorio", [dict(via=nombre, archivo=os.path.basename(ruta),
                                                     personas=res["personas"], geometria=caja)],
                      f"Recorte para el Laboratorio Peatonal: {nombre}", ogr.wkbPolygon, categoria="base")
        ctx.log(f"Escenario del Laboratorio Peatonal: {os.path.basename(ruta)} ({res['personas']} personas, "
                f"{res['origenes']} orígenes, {res['destinos']} destinos, {res['flujos']} flujos)")
        return dict(res, via=nombre, archivo=os.path.basename(ruta))

    def _reporte(self, ctx, P, red, sim, regs, mz, salida_s, fuente_inund, destino_txt, avisos, zona_txt):
        est, lleg = sim["estado"], sim["llegada"]
        n = len(est)
        a_salvo = int((est == 2).sum())
        alc = int((est == 3).sum())
        pend = int(((est == 0) | (est == 1)).sum())
        sin_ruta = int(sim["sin_ruta"].sum())
        tl = lleg[est == 2] / 60
        curva = []
        for t, _, _, e in sim["fotos"]:
            if abs(t / 60 - round(t / 60)) < 1e-6 and round(t / 60) % 2 == 0:
                curva.append((int(round(t / 60)), int((e == 2).sum()), int((e == 3).sum())))
        resumen = dict(laboratorio=self._lab, personas=n, a_salvo=a_salvo, alcanzados=alc, sin_terminar=pend,
                       sin_terminar_fuera_del_agua=self._fuera_agua, sin_ruta=sin_ruta,
                       pct_a_salvo=round(100 * a_salvo / n, 1),
                       t50_min=round(float(np.median(tl)), 1) if len(tl) else None,
                       t90_min=round(float(np.percentile(tl, 90)), 1) if len(tl) else None,
                       manzanas=len(set(mz.tolist())), tramos_criticos=self._top)
        ya = int((lleg == 0).sum())
        if ya:
            avisos.insert(0, f"{ya} personas viven junto a la zona segura (borde de la zona a evacuar) y "
                             "cuentan a salvo desde el inicio.")
        if sin_ruta:
            avisos.append(f"{sin_ruta} personas sin ruta a la zona segura (red desconectada en el área).")
        avisos += [
            "Población residente del Censo 2024 (escenario nocturno). De día el Plan tiene mucha más "
            "gente (trabajo, comercio, turismo, puerto): use el multiplicador de población para escenarios.",
            "El avance del agua es ilustrativo (interpolado por distancia a la costa); la carta SHOA da la "
            "extensión máxima, no la dinámica. Para tiempos de llegada por calle se requiere modelación "
            "hidrodinámica.",
            "El DEM Copernicus es un modelo de superficie (incluye edificios) de 30 m: la cota segura y las "
            "pendientes son aproximadas. Con curvas municipales o LiDAR mejora.",
            "No considera ascensores (sin energía tras el sismo), vehículos, escombros ni cierres de calles.",
        ]
        res = Resultado(self.id, resumen=resumen, avisos=avisos)
        L = [f"# {self.titulo}", "",
             f"- Personas a evacuar: **{n}** ({resumen['manzanas']} manzanas {zona_txt}; agua según {fuente_inund})",
             f"- Destino: {destino_txt}",
             f"- Primera ola a los {P['llegada_agua_min']:g} min; extensión máxima a los "
             f"{P['inundacion_maxima_min']:g} min",
             f"- Salida: {P['demora_sismo_min']:g} min de sismo + reacción media {P['reaccion_media_min']:g} min",
             f"- **A salvo antes del agua: {a_salvo} ({resumen['pct_a_salvo']} %)**; alcanzadas: {alc}; "
             f"sin terminar al final: {pend} (de ellas {self._fuera_agua} fuera del área que alcanza el agua, "
             f"pero aún bajo la zona segura)",
             f"- Tiempo de llegada a la zona segura: mediana {resumen['t50_min']} min, "
             f"90 % {resumen['t90_min']} min", "",
             "## Avance de la evacuación", "", "| Minuto | A salvo | Alcanzadas |", "|---|---|---|"]
        L += [f"| {m} | {s} | {a} |" for m, s, a in curva]
        L += ["", "## Tramos más congestionados", "",
              "| Vía | Tipo | Personas | Densidad máx. (p/m²) | Nivel Fruin |", "|---|---|---|---|---|"]
        L += [f"| {nm} | {tp} | {ps} | {dm:.2f} | {nivel_fruin(dm)} |" for nm, tp, ps, dm in self._top]
        if self._lab:
            lb = self._lab
            L += ["", f"## Escenario para el Laboratorio Peatonal: {lb['via']}", "",
                  f"`{lb['archivo']}` recorta una ventana de {lb['ventana_m'][0]} × {lb['ventana_m'][1]} m con "
                  f"{lb['personas']} personas que el modelo de ciudad hizo pasar por ahí, {lb['origenes']} orígenes "
                  f"(donde entran a la ventana), {lb['destinos']} destinos (donde salen o llegan a la zona segura) "
                  f"y {lb['flujos']} flujos minuto a minuto. En el modelo de ciudad cruzan la ventana en "
                  f"{lb['tiempo_medio_s']} s en promedio (90 %: {lb['tiempo_p90_s']} s); compárelo con el "
                  f"«T. medio de viaje» del Laboratorio. Ábralo en el Laboratorio con el botón "
                  f"«Importar escenario» (sección Editor de escenario).",
                  "", "| Origen | Personas |", "|---|---|"]
            L += [f"| {k} | {n} |" for k, n in lb["por_origen"].items()]
        L += ["", "Los flujos por minuto de los tramos más cargados quedan en "
              "`flujos_laboratorio_peatonal.csv`.",
              "", "## Métodos", "",
              "- Velocidad según pendiente: Tobler (1993); escaleras 0,5 (subida) y 0,6 (bajada) de la velocidad propia.",
              "- Congestión: diagrama fundamental de Weidmann (1993); nivel de servicio de Fruin (1971).",
              "- Reacción: demora del sismo + distribución de Rayleigh.",
              "- Ruta de menor tiempo (Dijkstra) a la zona segura más cercana, recalculada cada minuto con la "
              "congestión; un tramo con 4 personas/m² no admite más y se forma cola.",
              "", "## Avisos", ""] + [f"- {a}" for a in avisos] + ["", f"> {self.advertencia}"]
        res.reporte_md = "\n".join(L)
        return res
