# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Motor: información oficial de SENAPRED para cada elemento expuesto.

No modela amenazas. Para cada punto (colegio, centro de salud, edificio, o la capa que
indique el usuario) consulta la cartografía oficial publicada por SENAPRED en el Visor
Chile Preparado y la reproduce tal cual:
- si está dentro del área de evacuación por tsunami (y su sector) y la distancia en línea
  recta al punto de encuentro más cercano;
- la clase de peligro volcánico que lo cubre y el volcán activo más cercano;
- la clase de recurrencia de incendios forestales.
Es la referencia oficial con la que se contrastan los modelos de RiesgoGIS."""
import numpy as np
from osgeo import ogr, osr

from . import Motor, registrar
from .cuencas import TIPOS_OSM, leer_puntos
from ..contexto import Insumo
from ..grilla import _srs
from ..modelo import Parametro, Resultado

RANGO = {"muy alta": 5, "muy alto": 5, "alta": 4, "alto": 4, "moderada": 3, "moderado": 3,
         "media": 3, "medio": 3, "baja": 2, "bajo": 2, "muy baja": 1, "muy bajo": 1}


def leer_capa(cap, epsg):
    """Entidades de una capa (Capa de RiesgoGIS o None) en el SRC de la grilla:
    lista de (geometría, dict de atributos con nombres en minúscula)."""
    if cap is None or not cap.ruta:
        return []
    ds = ogr.Open(cap.ruta)
    lyr = ds.GetLayerByName(cap.capa) if cap.capa else ds.GetLayer(0)
    dst = _srs(epsg)
    dst.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    src = lyr.GetSpatialRef()
    ct = None
    if src is not None:
        src = src.Clone()
        src.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        if not src.IsSame(dst):
            ct = osr.CoordinateTransformation(src, dst)
    out = []
    for f in lyr:
        g = f.GetGeometryRef()
        if g is None or g.IsEmpty():
            continue
        g = g.Clone()
        if ct:
            g.Transform(ct)
        if not g.IsValid():
            g = g.Buffer(0)
        out.append((g, {k.lower(): v for k, v in f.items().items()}))
    return out


def campo(attrs, *nombres):
    for n in nombres:
        v = attrs.get(n)
        if v not in (None, ""):
            return str(v).strip()
    return ""


FUERA = "Fuera de zonas clasificadas por SENAPRED"
SIN_RESPUESTA = "Sin dato (servicio de SENAPRED sin respuesta)"
ESTADOS = {"datos": "respondió con entidades en el área", "vacia": "respondió sin entidades en el área",
           "fallo": "no respondió", "omitida": "no solicitada"}
NOMBRES_CAPA = {"evacuacion": "Área de evacuación por tsunami", "puntos_encuentro": "Puntos de encuentro por tsunami",
                "peligro_volcanico": "Peligro volcánico", "volcanes": "Volcanes activos",
                "recurrencia_incendios": "Recurrencia de incendios forestales"}


def estado_capa(ctx, nombre, capa):
    """Distingue «SENAPRED no registra nada aquí» de «el servicio no respondió»: no es lo mismo."""
    if capa is not None:
        return "datos"
    if nombre in getattr(ctx, "capas_fallidas", set()):
        return "fallo"
    if nombre in ctx.capas:
        return "vacia"
    return "omitida"


def cercano(p, entidades, max_m):
    """(distancia, atributos) de la entidad más cercana a `p` dentro de `max_m`, o (None, {})."""
    mejor, attrs = None, {}
    for g, a in entidades:
        d = p.Distance(g)
        if d <= max_m and (mejor is None or d < mejor):
            mejor, attrs = d, a
    return mejor, attrs


@registrar
class InformacionOficialSenapred(Motor):
    id = "oficial_senapred"
    titulo = "Información oficial SENAPRED por elemento expuesto"
    grupo = "Análisis integrado y respuesta"
    naturaleza = "agregacion"
    referencias = [
        "Servicio Nacional de Prevención y Respuesta ante Desastres (2024). Visor Chile Preparado: áreas de "
        "evacuación y puntos de encuentro por tsunami, peligro volcánico, volcanes activos y recurrencia de "
        "incendios forestales (servicios ArcGIS públicos).",
        "SENAPRED indica que el despliegue del visor es referencial; los atributos se reproducen sin modificar.",
        "Distancias en línea recta, no por la red de calles (la ruta real de evacuación es más larga).",
    ]
    descripcion = ("Para cada colegio, centro de salud u otro punto, reproduce la información oficial de "
                   "SENAPRED: área de evacuación por tsunami y punto de encuentro más cercano, peligro "
                   "volcánico, volcán activo más cercano y recurrencia de incendios forestales.")
    insumos = [
        Insumo("puntos", "Elementos expuestos", "exposicion", "vector", "osm_equipamiento",
               ayuda="Vacío = colegios, salud, bomberos y policía de OpenStreetMap. Acepta puntos o polígonos."),
        Insumo("evacuacion", "Área de evacuación por tsunami", "amenaza", "vector",
               "senapred_tsunami_evacuacion", requerido=False, tolerante=True),
        Insumo("puntos_encuentro", "Puntos de encuentro por tsunami", "base", "vector",
               "senapred_puntos_encuentro", requerido=False, tolerante=True,
               opciones_defecto={"margen_km": 5}),
        Insumo("peligro_volcanico", "Peligro volcánico", "amenaza", "vector",
               "senapred_peligro_volcanico", requerido=False, tolerante=True),
        Insumo("volcanes", "Volcanes activos", "amenaza", "vector", "senapred_volcanes",
               requerido=False, tolerante=True, opciones_defecto={"margen_km": 100}),
        Insumo("recurrencia_incendios", "Recurrencia de incendios forestales", "amenaza", "vector",
               "senapred_recurrencia_incendios", requerido=False, tolerante=True),
    ]
    parametros = [
        Parametro("radio_pe_m", "Radio de búsqueda del punto de encuentro (m)", "float", 5000, 100, 50000),
        Parametro("radio_volcan_km", "Radio de búsqueda de volcanes activos (km)", "float", 60, 1, 300),
        Parametro("max_puntos", "Máximo de elementos a analizar", "int", 2000, 1, 50000),
    ]

    def ejecutar(self, ctx, salida):
        g = ctx.grilla
        P = {**self.parametros_por_defecto(), **ctx.params}
        cap = ctx.obtener_opcional("puntos")
        if cap is None:
            raise ValueError("No hay elementos expuestos en el área (revise la capa de puntos).")
        puntos, fuera = leer_puntos(cap.ruta, cap.capa, g, int(P["max_puntos"]))
        ctx.progreso(20)
        capas = {k: ctx.obtener_opcional(k) for k in
                 ("evacuacion", "puntos_encuentro", "peligro_volcanico", "volcanes", "recurrencia_incendios")}
        ent = {k: leer_capa(c, g.epsg) for k, c in capas.items()}
        estado = {k: estado_capa(ctx, k, c) for k, c in capas.items()}
        consultada = {k: estado[k] in ("datos", "vacia") for k in capas}   # SENAPRED respondió
        ctx.progreso(60)
        disponibles = [k for k, c in capas.items() if c is not None]
        hay_nombre_pe = any(campo(a, "nombre_pe") for _, a in ent["puntos_encuentro"])
        regs = []
        for k, pto in enumerate(puntos):
            ctx.verificar_cancelacion()
            p = ogr.Geometry(ogr.wkbPoint)
            p.AddPoint_2D(pto["x"], pto["y"])
            r = dict(nombre=str(pto.get("nombre") or ""),
                     tipo=TIPOS_OSM.get(str(pto.get("subtipo") or pto.get("tipo") or ""),
                                        str(pto.get("subtipo") or pto.get("tipo") or "")))
            if estado["evacuacion"] != "omitida":
                dentro = [a for gg, a in ent["evacuacion"] if gg.Intersects(p)]
                r["tsunami_evacuacion"] = (SIN_RESPUESTA if not consultada["evacuacion"]
                                           else "Dentro" if dentro else "Fuera")
                r["tsunami_comuna"] = campo(dentro[0], "nom_com", "comuna", "sector") if dentro else ""
            if estado["puntos_encuentro"] != "omitida":
                d, a = cercano(p, ent["puntos_encuentro"], P["radio_pe_m"])
                r["pe_distancia_m"] = None if d is None else round(d)
                r["pe_codigo"] = (campo(a, "name", "codigo", "cod_pe") if d is not None
                                  else SIN_RESPUESTA if not consultada["puntos_encuentro"]
                                  else f"Ninguno a menos de {P['radio_pe_m'] / 1000:g} km")
                if hay_nombre_pe:
                    r["pe_nombre"] = campo(a, "nombre_pe")
            if estado["peligro_volcanico"] != "omitida":
                clases = [campo(a, "peligro", "categoria", "grado") for gg, a in ent["peligro_volcanico"]
                          if gg.Intersects(p)]
                clases = [c for c in clases if c]
                r["peligro_volcanico"] = (SIN_RESPUESTA if not consultada["peligro_volcanico"] else
                                          max(clases, key=lambda c: RANGO.get(c.lower(), 0)) if clases else FUERA)
            if estado["volcanes"] != "omitida":
                d, a = cercano(p, ent["volcanes"], P["radio_volcan_km"] * 1000)
                r["volcan_cercano"] = (campo(a, "volcan", "nombre") if d is not None
                                       else SIN_RESPUESTA if not consultada["volcanes"]
                                       else f"Ninguno a menos de {P['radio_volcan_km']:g} km")
                r["volcan_distancia_km"] = None if d is None else round(d / 1000, 1)
                r["volcan_categoria"] = campo(a, "categoria", "ranking", "peligrosidad")
            if estado["recurrencia_incendios"] != "omitida":
                clases = [campo(a, "recurrencia", "clase", "categoria") for gg, a in ent["recurrencia_incendios"]
                          if gg.Intersects(p)]
                clases = [c for c in clases if c]
                r["recurrencia_incendios"] = (SIN_RESPUESTA if not consultada["recurrencia_incendios"] else
                                              max(clases, key=lambda c: RANGO.get(c.lower(), 0)) if clases else FUERA)
            r["geometria"] = p
            regs.append(r)
            ctx.progreso(60 + 35 * (k + 1) / max(len(puntos), 1))

        if regs:
            salida.vector("exposicion_oficial", regs, "Elementos expuestos con información oficial SENAPRED",
                          geom_tipo=ogr.wkbPoint, categoria="exposicion")
        for k, c in capas.items():                     # copia fiel de cada capa oficial usada
            if c is not None and ent[k]:
                gt = ent[k][0][0].GetGeometryType()
                salida.vector(f"senapred_{k}", [dict(a, geometria=gg) for gg, a in ent[k]], c.meta.titulo,
                              geom_tipo=gt, categoria=c.meta.categoria)

        n_ev = sum(r.get("tsunami_evacuacion") == "Dentro" for r in regs)
        def conteo(campo_):
            d = {}
            for r in regs:
                v = r.get(campo_) or ""
                if v and v not in (FUERA, SIN_RESPUESTA):
                    d[v] = d.get(v, 0) + 1
            return d
        pe = [r["pe_distancia_m"] for r in regs if r.get("tsunami_evacuacion") == "Dentro"
              and r.get("pe_distancia_m") is not None]
        resumen = dict(elementos=len(regs), capas_oficiales=disponibles,
                       estado_capas={k: ESTADOS[v] for k, v in estado.items()},
                       dentro_evacuacion_tsunami=n_ev if consultada["evacuacion"] else None,
                       peligro_volcanico=conteo("peligro_volcanico"),
                       recurrencia_incendios=conteo("recurrencia_incendios"),
                       pe_distancia_mediana_m=round(float(np.median(pe))) if pe else None)
        avisos = []
        if fuera:
            avisos.append(f"{fuera} elemento(s) fuera del área de análisis se omitieron.")
        vacias = [NOMBRES_CAPA[k] for k, v in estado.items() if v == "vacia"]
        fallos = [NOMBRES_CAPA[k] for k, v in estado.items() if v == "fallo"]
        if vacias:
            avisos.append("SENAPRED respondió sin entidades en el área para: " + ", ".join(vacias)
                          + ". Significa que su cartografía no registra esas zonas aquí.")
        if fallos:
            avisos.append("El servicio de SENAPRED no respondió para: " + ", ".join(fallos)
                          + ". Esos campos quedan «sin dato»: la ausencia de datos no significa ausencia de amenaza.")
        res = Resultado(self.id, resumen=resumen, avisos=avisos)
        L = [f"# {self.titulo}", "",
             "Información reproducida de SENAPRED (Visor Chile Preparado, 2024), sin modelación de RiesgoGIS.", "",
             f"- Elementos analizados: {len(regs)}", "",
             "| Capa oficial consultada | Estado | Entidades |", "|---|---|---|"]
        L += [f"| {NOMBRES_CAPA[k]} | {ESTADOS[estado[k]]} | {len(ent[k])} |" for k in capas]
        L += [""]
        if consultada["evacuacion"]:
            L.append(f"- Dentro del área de evacuación por tsunami: {n_ev}"
                     + (f"; distancia mediana en línea recta al punto de encuentro: {resumen['pe_distancia_mediana_m']} m"
                        if pe else ""))
        for etiqueta, clave in (("Peligro volcánico", "peligro_volcanico"),
                                ("Recurrencia de incendios forestales", "recurrencia_incendios")):
            if consultada[clave]:
                d = resumen[clave]
                L.append(f"- {etiqueta}: " + (", ".join(f"{k} {v}" for k, v in
                         sorted(d.items(), key=lambda kv: -RANGO.get(kv[0].lower(), 0))) or "ningún elemento en zona clasificada"))
        cols = [c for c in ("tsunami_evacuacion", "pe_codigo", "pe_distancia_m", "peligro_volcanico",
                            "recurrencia_incendios") if any(c in r for r in regs)]
        if regs and cols:
            enc = {"tsunami_evacuacion": "Evacuación tsunami", "pe_codigo": "Punto de encuentro (código SENAPRED)",
                   "pe_distancia_m": "Distancia en línea recta (m)",
                   "peligro_volcanico": "Peligro volcánico", "recurrencia_incendios": "Recurrencia incendios"}
            L += ["", "| Elemento | Tipo | " + " | ".join(enc[c] for c in cols) + " |",
                  "|---|---|" + "---|" * len(cols)]
            orden = sorted(regs, key=lambda r: (r.get("tsunami_evacuacion") != "Dentro",
                                                -RANGO.get(str(r.get("peligro_volcanico", "")).lower(), 0),
                                                -RANGO.get(str(r.get("recurrencia_incendios", "")).lower(), 0)))
            for r in orden[:60]:
                L.append(f"| {r['nombre'] or '(sin nombre)'} | {r['tipo']} | "
                         + " | ".join("" if r.get(c) is None else str(r.get(c)) for c in cols) + " |")
        L += ["", "## Avisos", ""] + [f"- {a}" for a in avisos] + ["", f"> {self.advertencia}"]
        res.reporte_md = "\n".join(L)
        return res
