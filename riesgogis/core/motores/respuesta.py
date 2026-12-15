# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Motor: tiempo de respuesta de emergencia por manzana.

Tiempo de viaje en vehículo por la red de calles desde el cuartel de bomberos, el centro
de salud y la unidad policial más cercanos hasta cada manzana, con velocidad según el
tipo de vía y descuento por pendiente. Si se indica un resultado de amenaza de RiesgoGIS,
marca las manzanas expuestas que quedan lejos de toda ayuda."""
import numpy as np
from osgeo import ogr, osr

from . import Motor, registrar
from ..contexto import Insumo
from ..evacuacion import Red
from ..modelo import Parametro, Resultado
from ..poblacion import CAMPOS, NOMBRES, fracciones, manzanas_en_grilla
from .evacuacion import _leer_red, muestrear
from .multiamenaza import niveles

# velocidad de un vehículo de emergencia en zona urbana (km/h) por tipo de vía de OSM
VELOCIDAD = {"motorway": 80, "motorway_link": 50, "trunk": 70, "trunk_link": 45, "primary": 50,
             "primary_link": 40, "secondary": 45, "secondary_link": 35, "tertiary": 40, "tertiary_link": 30,
             "unclassified": 35, "residential": 30, "living_street": 15, "service": 20, "road": 30, "track": 15}
SERVICIOS = {"bomberos": "Bomberos", "salud": "Salud", "policia": "Policía"}
BANDAS = (4, 8, 12)


def _vehicular(lineas):
    return [ln for ln in lineas if (ln[1] or "residential") in VELOCIDAD]


def _bases(capa, g):
    ds = ogr.Open(capa.ruta)
    lyr = ds.GetLayerByName(capa.capa) if capa.capa else ds.GetLayer(0)
    src = lyr.GetSpatialRef()
    dst = osr.SpatialReference()
    dst.ImportFromEPSG(g.epsg)
    dst.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    if src is not None:
        src = src.Clone()
        src.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    ct = osr.CoordinateTransformation(src, dst) if src is not None else None
    d = lyr.GetLayerDefn()
    campos = [d.GetFieldDefn(i).GetName().lower() for i in range(d.GetFieldCount())]
    out = {}
    for f in lyr:
        geo = f.GetGeometryRef()
        if geo is None:
            continue
        geo = geo.Clone()
        if ct:
            geo.Transform(ct)
        p = geo if geo.GetGeometryType() in (ogr.wkbPoint, ogr.wkbPoint25D) else geo.Centroid()
        tipo = str(f.GetField(campos.index("tipo")) if "tipo" in campos else "bomberos").lower()
        tipo = {"policía": "policia", "fire_station": "bomberos", "hospital": "salud", "clinic": "salud"}.get(tipo, tipo)
        nombre = f.GetField(campos.index("nombre")) if "nombre" in campos else ""
        out.setdefault(tipo, []).append((p.GetX(), p.GetY(), nombre or ""))
    return out


@registrar
class RespuestaEmergencia(Motor):
    id = "respuesta_emergencia"
    titulo = "Tiempo de respuesta de emergencia"
    naturaleza = "modelo"
    referencias = [
        'Dijkstra, E.W. (1959). Numerische Mathematik 1: 269–271 (ruta de menor tiempo).',
        'Velocidades por tipo de vía de OpenStreetMap declaradas en el código (supuestos, sin calibración con tiempos reales de despacho).',
        'Ubicación de cuarteles, centros de salud y unidades policiales según OpenStreetMap.',
    ]
    grupo = "Análisis integrado y respuesta"
    descripcion = ("Minutos que tarda un vehículo desde el cuartel de bomberos, el centro de salud y la unidad "
                   "policial más cercanos hasta cada manzana, por la red de calles. Con un resultado de amenaza, "
                   "señala las manzanas expuestas que quedan lejos de toda ayuda.")
    insumos = [
        Insumo("poblacion", "Manzanas con población (Censo 2024, INE)", "exposicion", "vector", None),
        Insumo("red", "Red vial", "base", "vector", "osm_red",
               ayuda="Vacío = OpenStreetMap. Se usan solo vías para vehículos (no veredas ni escaleras)."),
        Insumo("servicios", "Bomberos, salud y policía", "base", "vector", "osm_servicios",
               ayuda="Vacío = OpenStreetMap. Una capa propia de puntos con campo «tipo» (bomberos, salud, "
                     "policia) y «nombre»; sin campo tipo se toman como cuarteles de bomberos."),
        Insumo("dem", "Modelo digital de elevación", "base", "raster", "copernicus_dem"),
        Insumo("amenaza", "Resultado de amenaza de RiesgoGIS (opcional)", "amenaza", "raster", None,
               requerido=False, opciones_fijas=dict(remuestreo="near"),
               ayuda="Por ejemplo distancia_combustible_alto.tif, llegada_fuego.tif o exposicion_tsunami.tif."),
    ]
    parametros = [
        Parametro("umbral_min", "Tiempo máximo aceptable de llegada (min)", "float", 8.0, 1, 60,
                  "Manzanas expuestas sobre este tiempo quedan marcadas como lejos de ayuda."),
        Parametro("nivel_amenaza", "Nivel de amenaza que cuenta como expuesto (1 baja, 2 media, 3 alta)",
                  "int", 2, 1, 3),
        Parametro("factor_velocidad", "Factor de velocidad (tráfico, emergencia simultánea)", "float", 1.0, 0.2, 2.0),
    ]

    def ejecutar(self, ctx, salida):
        g = ctx.grilla
        P = {**self.parametros_por_defecto(), **ctx.params}
        dem = ctx.obtener("dem").datos
        lineas, _ = _leer_red(ctx.obtener("red"), g)
        lineas = _vehicular(lineas)
        if not lineas:
            raise RuntimeError("La red no tiene vías para vehículos en el área.")
        red = Red(lineas, lambda x, y: muestrear(dem, g, x, y), tipos=set(VELOCIDAD))
        v_kmh = np.array([VELOCIDAD.get(str(t), 30) for t in red.tipo], float) * float(P["factor_velocidad"])
        dz = red.z[red.v] - red.z[red.u]
        pend = np.abs(np.where(np.isfinite(dz), dz, 0) / red.largo)
        v_kmh = v_kmh * np.where(pend > 0.20, 0.5, np.where(pend > 0.10, 0.75, 1.0))
        costo_min = red.largo / (v_kmh / 3.6) / 60.0
        ctx.log(f"Red vial: {red.n_nodos} nodos, {red.n_tramos} tramos")
        ctx.progreso(25)
        bases = _bases(ctx.obtener("servicios"), g)
        regs, idx, campos = manzanas_en_grilla(ctx.obtener("poblacion"), g, ctx.params.get("campo_poblacion"))
        if not regs:
            raise RuntimeError("No hay manzanas en el área.")
        claves = [c for c in CAMPOS if c in campos]
        cx = np.array([r["geom"].PointOnSurface().GetX() for r in regs])
        cy = np.array([r["geom"].PointOnSurface().GetY() for r in regs])
        nodo_mz, d_mz = red.mas_cercano(cx, cy)
        tiempos, usados = {}, {}
        for tipo in SERVICIOS:
            pts = bases.get(tipo, [])
            if not pts:
                ctx.aviso(f"No hay {SERVICIOS[tipo].lower()} en la capa de servicios: no se calcula su tiempo.")
                continue
            px = np.array([p[0] for p in pts])
            py = np.array([p[1] for p in pts])
            nb, dist = red.mas_cercano(px, py)
            lejanas = dist > 500
            if lejanas.all():
                ctx.aviso(f"Ningún punto de {SERVICIOS[tipo].lower()} está a menos de 500 m de la red del área.")
                continue
            if lejanas.any():
                ctx.aviso(f"{int(lejanas.sum())} punto(s) de {SERVICIOS[tipo].lower()} fuera del área de la red "
                          "(a más de 500 m); amplíe el área para incluirlos.")
            nb = nb[~lejanas]
            fuente = np.zeros(red.n_nodos, bool)
            fuente[nb] = True
            t, _ = red.rutas_a_seguro(fuente, costo_min)
            # tramo final a pie de calle hasta la manzana: 20 km/h
            tiempos[tipo] = t[nodo_mz] + d_mz / (20 / 3.6) / 60.0
            usados[tipo] = int((~lejanas).sum())
        if not tiempos:
            raise RuntimeError("La capa de servicios no tiene bomberos, salud ni policía.")
        ctx.progreso(60)
        expuesta = np.zeros(len(regs), bool)
        cap_a = ctx.obtener_opcional("amenaza")
        if cap_a is not None and cap_a.datos is not None:
            nv = niveles(cap_a.datos, cap_a.meta.url or cap_a.meta.titulo)
            expuesta = fracciones(regs, idx, nv >= int(P["nivel_amenaza"]), g) >= 0.10
        u = float(P["umbral_min"])
        t_min = np.nanmin(np.vstack([v for v in tiempos.values()]), axis=0)
        lejos = expuesta & (t_min > u)
        recs = []
        for i, r in enumerate(regs):
            rec = dict(cod_manzana=r["cod"], **{c: r[c] for c in claves})
            for tipo, t in tiempos.items():
                rec[f"min_{tipo}"] = round(float(t[i]), 1) if np.isfinite(t[i]) else None
            rec.update(expuesta=int(expuesta[i]), lejos_de_ayuda=int(lejos[i]), geometria=r["geom"])
            recs.append(rec)
        salida.vector("respuesta", recs, "Tiempo de respuesta por manzana", ogr.wkbMultiPolygon,
                      categoria="resultado", descripcion="Minutos en vehículo desde el servicio más cercano")
        # isócronas de bomberos sobre la red
        if "bomberos" in tiempos:
            fuente = np.zeros(red.n_nodos, bool)
            px = np.array([p[0] for p in bases["bomberos"]])
            py = np.array([p[1] for p in bases["bomberos"]])
            nb, dist = red.mas_cercano(px, py)
            fuente[nb[dist <= 500]] = True
            tn, _ = red.rutas_a_seguro(fuente, costo_min)
            rt = []
            for e in range(red.n_tramos):
                tt = min(tn[red.u[e]], tn[red.v[e]])
                if not np.isfinite(tt):
                    continue
                ln = ogr.Geometry(ogr.wkbLineString)
                ln.AddPoint_2D(float(red.x[red.u[e]]), float(red.y[red.u[e]]))
                ln.AddPoint_2D(float(red.x[red.v[e]]), float(red.y[red.v[e]]))
                rt.append(dict(minutos=round(float(tt), 1), tipo=str(red.tipo[e]), geometria=ln))
            salida.vector("isocronas_bomberos", rt, "Minutos desde el cuartel de bomberos más cercano")
        recs_b = []
        for tipo, pts in bases.items():
            for x, y, nom in pts:
                p = ogr.Geometry(ogr.wkbPoint)
                p.AddPoint_2D(x, y)
                recs_b.append(dict(tipo=tipo, nombre=nom, geometria=p))
        salida.vector("servicios", recs_b, "Bomberos, salud y policía", ogr.wkbPoint, categoria="base")
        ctx.progreso(85)
        # ---------------- resumen
        bandas = {}
        for tipo, t in tiempos.items():
            fila = {}
            lim = (0,) + BANDAS + (np.inf,)
            for a, b in zip(lim[:-1], lim[1:]):
                sel = (t > a) & (t <= b) if a > 0 else (t <= b)
                etq = f"≤ {b:g} min" if a == 0 else (f"{a:g}–{b:g} min" if np.isfinite(b) else f"> {a:g} min")
                fila[etq] = dict(manzanas=int(sel.sum()), **{c: int(sum(r[c] for r, s in zip(regs, sel) if s))
                                                            for c in claves})
            bandas[SERVICIOS[tipo]] = fila
        peores = sorted((i for i in range(len(regs)) if lejos[i]), key=lambda i: -regs[i]["personas"])[:20]
        resumen = dict(servicios=usados, umbral_min=u, por_tiempo=bandas,
                       expuestas=int(expuesta.sum()), lejos_de_ayuda=int(lejos.sum()),
                       personas_lejos=int(sum(regs[i]["personas"] for i in np.nonzero(lejos)[0])),
                       peores=[dict(cod_manzana=regs[i]["cod"], personas=int(regs[i]["personas"]),
                                    **{f"min_{k}": round(float(v[i]), 1) for k, v in tiempos.items()})
                               for i in peores])
        avisos = ctx.avisos + [
            "Velocidades típicas de un vehículo de emergencia por tipo de vía, con descuento en pendientes "
            "sobre 10 % y 20 %. No considera tráfico, sentido de tránsito, calles cortadas ni la disponibilidad "
            "real de carros.",
            "Servicios de OpenStreetMap: revise que estén todos los cuarteles y centros de salud del área "
            "(puede entregar una capa propia)."]
        res = Resultado(self.id, resumen=resumen, avisos=avisos)
        res.reporte_md = self._reporte(resumen, claves, cap_a is not None, avisos)
        return res

    def _reporte(self, s, claves, con_amenaza, avisos):
        fmt = lambda x: f"{x:,}".replace(",", ".")   # noqa: E731
        L = [f"# {self.titulo}", "",
             "- Servicios considerados: " + ", ".join(f"{SERVICIOS[k]} ({n})" for k, n in s["servicios"].items()),
             f"- Tiempo máximo aceptable: {s['umbral_min']:g} min", ""]
        if con_amenaza:
            L += [f"- **Manzanas expuestas a la amenaza: {fmt(s['expuestas'])}; lejos de toda ayuda (más de "
                  f"{s['umbral_min']:g} min): {fmt(s['lejos_de_ayuda'])}, con {fmt(s['personas_lejos'])} personas**", ""]
        for serv, fila in s["por_tiempo"].items():
            L += [f"## {serv}: población por tiempo de llegada", "",
                  "| Tiempo | Manzanas | " + " | ".join(NOMBRES[c] for c in claves) + " |",
                  "|---|---|" + "---|" * len(claves)]
            L += [f"| {b} | {fmt(x['manzanas'])} | " + " | ".join(fmt(x[c]) for c in claves) + " |"
                  for b, x in fila.items()]
            L.append("")
        if s["peores"]:
            ks = [k for k in s["peores"][0] if k.startswith("min_")]
            L += ["## Manzanas expuestas más pobladas lejos de ayuda", "",
                  "| Manzana | Personas | " + " | ".join(SERVICIOS[k[4:]] + " (min)" for k in ks) + " |",
                  "|---|---|" + "---|" * len(ks)]
            L += [f"| {p['cod_manzana']} | {p['personas']} | " + " | ".join(f"{p[k]:g}" for k in ks) + " |"
                  for p in s["peores"]]
            L.append("")
        L += ["## Avisos", ""] + [f"- {a}" for a in avisos] + ["", f"> {self.advertencia}"]
        return "\n".join(L)
