# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Motor: peligro de incendio en la interfaz urbano-forestal (IUF).

Índice transparente de peligro estructural (no meteorológico):
    peligro = combustible(CONAF) × factor_pendiente × factor_exposición_solar
- combustible: 0–1 según uso/subuso/tipo forestal del Catastro CONAF (plantaciones y
  matorral arborescente arriba; urbano, agrícola y agua abajo).
- pendiente: el fuego avanza más rápido ladera arriba (0,5 en plano → 1,0 desde 35°).
- exposición: en el hemisferio sur las laderas de solana (norte) son más secas
  (1,0 norte → 0,6 sur).
Los elementos expuestos se clasifican por su distancia al combustible de peligro alto
(interfaz ≤ 30 m, influencia ≤ 100 m y ≤ 400 m).

Si se entrega la cicatriz de un incendio (dNBR), se valida el índice: proporción del
área de cada clase que efectivamente se quemó. No considera viento ni humedad del
combustible, que dominan la propagación en eventos extremos."""
import os
import unicodedata

import numpy as np
from osgeo import gdal, ogr

from . import Motor, registrar
from ..contexto import Insumo
from ..grilla import proximidad_m
from ..hidrologia import pendiente_grados
from ..modelo import Parametro, Resultado
from ..poblacion import evaluar_poblacion
from ..salidas import evaluar_exposicion

CLASES = {1: "Baja", 2: "Media", 3: "Alta", 4: "Muy alta"}
CORTES = (0.25, 0.45, 0.65)


def _norm(t):
    return unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower()


def combustible(uso, subuso, tipo):
    """El subuso y tipo forestal mandan; el uso general solo si no hay coincidencia."""
    for texto in (f"{subuso} {tipo}", uso):
        v = _regla(_norm(texto))
        if v is not None:
            return v
    return 0.40


def _regla(t):
    reglas = [
        (("urbana", "ciudad", "industrial"), 0.10),
        (("cuerpos de agua", "nieve", "glaciar", "lago", "laguna", "rio "), 0.0),
        (("sin vegetacion", "playa", "duna", "roca", "afloramiento", "minera"), 0.05),
        (("humedal", "vega", "marisma"), 0.20),
        (("agricola", "rotacion cultivo", "cultivo"), 0.30),
        (("plantacion",), 1.00),
        (("bosque mixto",), 0.85),
        (("matorral arborescente",), 0.85),
        (("suculenta",), 0.60),
        (("matorral-pradera", "matorral pradera"), 0.75),
        (("matorral",), 0.80),
        (("pradera",), 0.65),
        (("nativo", "esclerofilo"), 0.60),
    ]
    for claves, v in reglas:
        if any(k in t for k in claves):
            return v
    return None


def rasterizar_combustible(capa, grilla, carpeta):
    """Calcula `comb` por polígono y lo rasteriza en la grilla (NaN sin dato)."""
    src = ogr.Open(capa.ruta)
    lyr = src.GetLayerByName(capa.capa) if capa.capa else src.GetLayer(0)
    d = lyr.GetLayerDefn()
    campos = {d.GetFieldDefn(i).GetName().lower(): d.GetFieldDefn(i).GetName()
              for i in range(d.GetFieldCount())}

    def val(f, *nombres):
        for n in nombres:
            if n in campos:
                v = f.GetField(campos[n])
                if v:
                    return str(v)
        return ""

    tmp = os.path.join(carpeta, "combustible_poligonos.gpkg")
    if os.path.exists(tmp):
        os.remove(tmp)
    ds = ogr.GetDriverByName("GPKG").CreateDataSource(tmp)
    out = ds.CreateLayer("comb", lyr.GetSpatialRef(), ogr.wkbUnknown)
    out.CreateField(ogr.FieldDefn("comb", ogr.OFTReal))
    out.CreateField(ogr.FieldDefn("clase", ogr.OFTString))
    od = out.GetLayerDefn()
    resumen = {}
    out.StartTransaction()
    for f in lyr:
        g = f.GetGeometryRef()
        if g is None:
            continue
        u, s, t = val(f, "uso", "uso_tierra"), val(f, "subuso"), val(f, "tipo_fores", "subtipofor")
        c = combustible(u, s, t)
        nf = ogr.Feature(od)
        nf.SetField("comb", c)
        nf.SetField("clase", f"{u} / {s}".strip(" /"))
        nf.SetGeometry(g.Clone())
        out.CreateFeature(nf)
        resumen[nf.GetField("clase")] = c
    out.CommitTransaction()
    drv = gdal.GetDriverByName("MEM")
    r = drv.Create("", grilla.ancho, grilla.alto, 1, gdal.GDT_Float32)
    r.SetGeoTransform(grilla.geotransform)
    r.SetProjection(grilla.wkt)
    r.GetRasterBand(1).Fill(-1)
    gdal.RasterizeLayer(r, [1], out, options=["ATTRIBUTE=comb"])
    arr = r.GetRasterBand(1).ReadAsArray().astype("float32")
    arr[arr < 0] = np.nan
    ds = None
    return arr, resumen


@registrar
class IncendioInterfaz(Motor):
    id = "incendio_interfaz"
    titulo = "Incendio en interfaz urbano-forestal (CONAF)"
    naturaleza = "indice"
    referencias = [
        'Combustibles según el Catastro de Uso de Suelo y Vegetación de CONAF.',
        'Factores de pendiente y exposición declarados en el código (criterio experto, sin calibración estadística). No considera viento ni humedad del combustible.',
    ]
    grupo = "Incendios forestales"
    descripcion = ("Peligro estructural de incendio según combustible (Catastro CONAF), pendiente y "
                   "exposición solar, y elementos expuestos por distancia al combustible peligroso. "
                   "Opcionalmente se valida con la cicatriz de un incendio real.")
    insumos = [
        Insumo("dem", "Modelo digital de elevación", "base", "raster", "copernicus_dem"),
        Insumo("vegetacion", "Uso de suelo / vegetación", "vulnerabilidad", "vector", "conaf_usos",
               ayuda="Vacío = Catastro CONAF (IDE Minagri). Debe tener campos uso/subuso o similares."),
        Insumo("exposicion", "Elementos expuestos", "exposicion", "vector", "exposicion_auto",
               requerido=False),
        Insumo("cicatriz", "Cicatriz de incendio para validar (dNBR, opcional)", "amenaza", "raster",
               None, requerido=False,
               ayuda="Raster dNBR de un incendio pasado en el área (p. ej. el que produce el motor de aluvión)."),
    ]
    parametros = [
        Parametro("dist_interfaz_m", "Distancia de interfaz directa (m)", "float", 30.0, 0, 500),
        Parametro("dist_influencia_m", "Distancia de zona de influencia (m)", "float", 100.0, 10, 2000),
        Parametro("dist_amortiguacion_m", "Distancia de amortiguación (m)", "float", 400.0, 50, 5000),
        Parametro("umbral_quemado", "dNBR mínimo para considerar quemado (validación)", "float", 0.27, 0.05, 1.0),
    ]

    def ejecutar(self, ctx, salida):
        g = ctx.grilla
        P = {**self.parametros_por_defecto(), **ctx.params}
        dem = ctx.obtener("dem").datos
        valido = np.isfinite(dem)
        ctx.progreso(20)
        veg = ctx.obtener("vegetacion")
        comb, clases_veg = rasterizar_combustible(veg, g, ctx.carpeta_insumos)
        ctx.progreso(45)
        pend = pendiente_grados(dem, g.res)
        gy, gx = np.gradient(np.nan_to_num(dem, nan=0.0), g.res)
        # aspecto: dirección de máxima bajada; 0 = ladera que mira al norte
        aspecto = np.arctan2(-gx, gy)             # radianes, 0 = norte (filas crecen al sur)
        f_pend = 0.5 + 0.5 * np.clip(pend, 0, 35) / 35.0
        f_asp = np.where(pend < 3, 0.8, 0.8 + 0.2 * np.cos(aspecto))
        peligro = comb * f_pend * f_asp
        peligro[~valido] = np.nan
        clase = np.zeros(g.forma, "uint8")
        with np.errstate(invalid="ignore"):
            clase[np.isfinite(peligro)] = 1
            for k, c in enumerate(CORTES, start=2):
                clase[peligro >= c] = k
        alto = clase >= 3
        dist = proximidad_m(alto, g) if alto.any() else np.full(g.forma, np.inf, "float32")
        ctx.progreso(65)

        salida.raster("dem", dem, "Elevación", "m", "elevacion", categoria="base")
        salida.raster("combustible", comb, "Combustible (CONAF)", "0-1", "combustible",
                      categoria="vulnerabilidad")
        salida.raster("indice_incendio", peligro, "Índice de peligro de incendio", "0-1", "combustible")
        salida.raster("peligro_incendio", clase, "Peligro de incendio", "clase", "incendio", "uint8", 0)
        salida.raster("distancia_combustible_alto", dist, "Distancia a combustible de peligro alto", "m",
                      "hand", categoria="resultado")

        zonas = {"interfaz": dist <= P["dist_interfaz_m"],
                 "influencia": dist <= P["dist_influencia_m"],
                 "amortiguacion": dist <= P["dist_amortiguacion_m"]}
        evaluar_poblacion(ctx, salida, zonas, {
            "interfaz": f"Interfaz (≤ {P['dist_interfaz_m']:g} m de combustible alto)",
            "influencia": f"Influencia (≤ {P['dist_influencia_m']:g} m)",
            "amortiguacion": f"Amortiguación (≤ {P['dist_amortiguacion_m']:g} m)"})
        expo = None
        cap_exp = ctx.obtener_opcional("exposicion")
        if cap_exp is not None:
            expo = evaluar_exposicion(ctx, salida, cap_exp, zonas)
        ctx.progreso(80)

        km2 = g.res ** 2 / 1e6
        resumen = dict(superficie_km2={CLASES[k]: round(float((clase == k).sum() * km2), 2) for k in CLASES},
                       expuestos=expo["por_zona"] if expo else None,
                       distancias_m=dict(interfaz=P["dist_interfaz_m"], influencia=P["dist_influencia_m"],
                                         amortiguacion=P["dist_amortiguacion_m"]))
        avisos = ["Índice estructural: no considera viento, humedad del combustible ni focos de ignición.",
                  f"Combustible asignado por reglas a {len(clases_veg)} clases de uso CONAF; "
                  "revise la tabla del reporte."]
        cic = ctx.obtener_opcional("cicatriz")
        if cic is not None:
            quem = (np.nan_to_num(cic.datos, nan=0) >= P["umbral_quemado"]) & valido
            val = {}
            for k, n in CLASES.items():
                m = clase == k
                if m.sum():
                    val[n] = dict(area_km2=round(float(m.sum() * km2), 2),
                                  quemado_pct=round(100 * float((quem & m).sum()) / float(m.sum()), 1),
                                  parte_del_area_quemada_pct=round(100 * float((quem & m).sum()) /
                                                                   max(float(quem.sum()), 1), 1))
            resumen["validacion"] = dict(area_quemada_km2=round(float(quem.sum() * km2), 2), por_clase=val,
                                         fuente=cic.meta.fuente, fecha=cic.meta.fecha_dato)
        res = Resultado(self.id, resumen=resumen, avisos=avisos)
        res.reporte_md = self._reporte(resumen, clases_veg, avisos)
        return res

    def _reporte(self, s, clases_veg, avisos):
        L = [f"# {self.titulo}", "", "| Clase | Superficie km² |", "|---|---|"]
        L += [f"| {k} | {v} |" for k, v in s["superficie_km2"].items()]
        if s.get("expuestos"):
            d = s["distancias_m"]
            L += ["", "## Elementos expuestos por distancia a combustible de peligro alto", "",
                  "| Zona | Expuestos |", "|---|---|"]
            et = {"interfaz": f"≤ {d['interfaz']:g} m", "influencia": f"≤ {d['influencia']:g} m",
                  "amortiguacion": f"≤ {d['amortiguacion']:g} m"}
            for z, c in s["expuestos"].items():
                L.append(f"| {et.get(z, z)} | " + (", ".join(f"{t}: {n}" for t, n in c.items()) or "0") + " |")
        if s.get("validacion"):
            v = s["validacion"]
            L += ["", "## Validación con incendio observado", "",
                  f"Fuente: {v['fuente']} ({v['fecha']}); área quemada {v['area_quemada_km2']} km².", "",
                  "| Clase | Superficie km² | % de la clase que se quemó | % del área quemada |",
                  "|---|---|---|---|"]
            for k, x in v["por_clase"].items():
                L.append(f"| {k} | {x['area_km2']} | {x['quemado_pct']} | {x['parte_del_area_quemada_pct']} |")
        L += ["", "## Combustible asignado por clase CONAF", "", "| Uso / subuso | Combustible |", "|---|---|"]
        L += [f"| {k} | {v:.2f} |" for k, v in sorted(clases_veg.items(), key=lambda x: -x[1])]
        L += ["", "## Avisos", ""] + [f"- {a}" for a in avisos] + ["", f"> {self.advertencia}"]
        return "\n".join(L)
