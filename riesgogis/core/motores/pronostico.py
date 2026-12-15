# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Motores de pronóstico (hasta 72 h o el rango pedido), animables en QGIS con el
Controlador Temporal: las capas con campo `hora` quedan configuradas como temporales.

- condiciones_72h: meteorología horaria del área, condiciones críticas de incendio
  (regla 30-30-30) y humedad actual de la vegetación (NDMI Sentinel-2).
- aluvion_pronostico: probabilidad de flujo de detritos post-incendio hora a hora
  (modelo M1 USGS) usando la lluvia pronosticada y la isoterma 0 °C."""

import numpy as np
from osgeo import ogr

from . import Motor, registrar
from .aluvion import clase_melton, preparar_cuencas, prob_m1, zona_impacto
from ..contexto import Insumo
from ..hidrologia import acumular, segmentos_cauce
from ..meteo import r15_desde_horaria, regla_30
from ..modelo import Parametro, Resultado
from ..poblacion import evaluar_poblacion
from ..salidas import evaluar_exposicion

NIVELES = ((0.75, "rojo"), (0.5, "naranjo"), (0.25, "amarillo"), (0.0, "verde"))

OPC_METEO = dict(modo="pronostico", dias="3", inicio="", fin="")
TIT_METEO = dict(modo="Meteorología: modo (pronostico | historico | observado)",
                 dias="Meteorología: días de pronóstico (1-16)",
                 inicio="Meteorología: inicio AAAA-MM-DD (solo histórico/observado)",
                 fin="Meteorología: fin AAAA-MM-DD (solo histórico/observado)")


DIAS = ("lun", "mar", "mié", "jue", "vie", "sáb", "dom")


def etiqueta(h):
    return f"{DIAS[h.weekday()]} {h:%d %H:%M}"


def nivel(p):
    if p is None or not np.isfinite(p):
        return "no aplica"
    for umbral, n in NIVELES:
        if p >= umbral:
            return n
    return "verde"


def insumo_meteo():
    return Insumo("meteo", "Meteorología horaria", "amenaza", "servicio", "open_meteo",
                  ayuda="Open-Meteo. Uso comercial: defina la variable de entorno OPENMETEO_APIKEY.",
                  opciones_defecto=dict(OPC_METEO), opciones_titulos=dict(TIT_METEO))


def _tabla_md(filas, columnas):
    L = ["| " + " | ".join(t for _, t in columnas) + " |", "|" + "---|" * len(columnas)]
    for f in filas:
        L.append("| " + " | ".join(str(f.get(c, "")) for c, _ in columnas) + " |")
    return L


# =============================================================================
@registrar
class Condiciones72h(Motor):
    id = "condiciones_72h"
    titulo = "Condiciones meteorológicas y de vegetación (pronóstico)"
    naturaleza = "indice"
    referencias = [
        'Pronóstico meteorológico horario de Open-Meteo.',
        'Regla 30-30-30 (temperatura sobre 30 °C, humedad bajo 30 % y viento sobre 30 km/h) como criterio operativo de condiciones críticas.',
        'Humedad de la vegetación con el índice NDMI de Sentinel-2.',
    ]
    grupo = "Incendios forestales"
    descripcion = ("Pronóstico horario del área (lluvia, viento, humedad, temperatura, isoterma 0 °C), "
                   "horas con condiciones críticas de incendio (regla 30-30-30) y humedad actual de "
                   "la vegetación medida con Sentinel-2. La capa horaria se anima con el Controlador "
                   "Temporal de QGIS.")
    insumos = [
        insumo_meteo(),
        Insumo("humedad", "Humedad actual de la vegetación (NDMI)", "vulnerabilidad", "raster",
               "sentinel2_humedad", requerido=False,
               ayuda="Vacío = imagen Sentinel-2 despejada más reciente (últimos 45 días)."),
    ]
    parametros = []

    def ejecutar(self, ctx, salida):
        g = ctx.grilla
        cap = ctx.obtener("meteo")
        met = cap.datos
        ctx.progreso(40)
        # capa horaria (ya escrita por el adaptador) -> se registra como salida animable
        salida.capas.append(cap)
        salida.archivos["meteo"] = f"{cap.ruta}|layername={cap.capa}"
        # campos resumen del período
        pp = met.datos["precipitation"]
        campos = {"pp_total_mm": ("precipitation", "Lluvia acumulada", "mm", np.sum),
                  "pp_max_hora_mm": ("precipitation", "Lluvia máxima en 1 h", "mm", np.max),
                  "viento_max_kmh": ("wind_speed_10m", "Viento máximo", "km/h", np.max),
                  "rafaga_max_kmh": ("wind_gusts_10m", "Ráfaga máxima", "km/h", np.max),
                  "hr_min_pct": ("relative_humidity_2m", "Humedad relativa mínima", "%", np.min),
                  "temp_max_c": ("temperature_2m", "Temperatura máxima", "°C", np.max)}
        if "freezing_level_height" in met.datos:
            campos["isoterma0_min_m"] = ("freezing_level_height", "Isoterma 0 °C mínima", "m", np.min)
        for nombre, (var, titulo, unidad, fn) in campos.items():
            serie = fn(met.datos[var], axis=1)
            from ..meteo import Meteo
            tmp = Meteo(met.lon, met.lat, [met.horas[0]], {var: serie[:, None]}, met.fuente, met.modo,
                        met.utc_offset_s)
            salida.raster(nombre, tmp.campo(var, 0, g), f"{titulo} ({met.horas[0]:%d/%m} – {met.horas[-1]:%d/%m})",
                          unidad, None, descripcion="Interpolado por distancia inversa desde la malla Open-Meteo")
        ctx.progreso(60)
        hum = ctx.obtener_opcional("humedad")
        if hum is not None:
            salida.raster("ndmi", hum.datos, hum.meta.titulo, "NDMI", "ndmi", categoria="vulnerabilidad")
        filas = met.resumen_horario()
        crit = regla_30(met.datos["temperature_2m"], met.datos["relative_humidity_2m"],
                        met.datos["wind_speed_10m"])
        horas_crit = int(crit.any(axis=0).sum())
        resumen = dict(
            periodo=[met.horas[0].isoformat(), met.horas[-1].isoformat()], modo=met.modo,
            puntos=len(met.lon), horas=met.n_horas,
            lluvia_total_max_mm=round(float(pp.sum(axis=1).max()), 1),
            lluvia_max_1h_mm=round(float(np.nanmax(pp)), 1),
            viento_max_kmh=round(float(np.nanmax(met.datos["wind_speed_10m"])), 0),
            rafaga_max_kmh=round(float(np.nanmax(met.datos["wind_gusts_10m"])), 0),
            hr_min_pct=round(float(np.nanmin(met.datos["relative_humidity_2m"])), 0),
            temp_max_c=round(float(np.nanmax(met.datos["temperature_2m"])), 1),
            horas_regla_30=horas_crit)
        if "freezing_level_height" in met.datos:
            resumen["isoterma0_min_m"] = round(float(np.nanmin(met.datos["freezing_level_height"])), 0)
        if hum is not None:
            v = hum.datos[np.isfinite(hum.datos)]
            resumen["ndmi"] = dict(fecha=ctx.cache.get("fecha_ndmi"), mediana=round(float(np.median(v)), 3),
                                   pct_seco=round(100 * float((v < 0).mean()), 1))
        avisos = ["Pronóstico de modelos numéricos globales/regionales: resolución de varios km; "
                  "no resuelve efectos locales de quebradas ni brisas."]
        res = Resultado(self.id, resumen=resumen, avisos=avisos)
        L = [f"# {self.titulo}", "",
             f"- Período: **{met.horas[0]:%Y-%m-%d %H:%M}** → **{met.horas[-1]:%Y-%m-%d %H:%M}** "
             f"(UTC{met.utc_offset_s / 3600:+.0f}), {len(met.lon)} puntos de malla, fuente {met.fuente}",
             f"- Lluvia acumulada máxima: **{resumen['lluvia_total_max_mm']} mm**; máxima en 1 h: "
             f"**{resumen['lluvia_max_1h_mm']} mm**",
             f"- Viento máximo {resumen['viento_max_kmh']:.0f} km/h (ráfagas {resumen['rafaga_max_kmh']:.0f}); "
             f"humedad mínima {resumen['hr_min_pct']:.0f} %; temperatura máxima {resumen['temp_max_c']} °C",
             f"- Horas con condiciones críticas de incendio (30-30-30) en algún punto: **{horas_crit}**"]
        if "isoterma0_min_m" in resumen:
            L.append(f"- Isoterma 0 °C mínima: {resumen['isoterma0_min_m']:.0f} m")
        if resumen.get("ndmi"):
            n = resumen["ndmi"]
            L.append(f"- Vegetación (Sentinel-2 {n['fecha']}): NDMI mediano {n['mediana']}, "
                     f"{n['pct_seco']} % del área con NDMI < 0 (seca)")
        L += ["", "## Evolución horaria (cada 3 h, media del área; lluvia = máximo entre puntos)", ""]
        sel = [dict(hora=etiqueta(f["hora"]), pp=round(f.get("pp_mm", 0), 1),
                    v=round(f.get("viento_kmh", 0)), r=round(f.get("rafaga_kmh", 0)),
                    hr=round(f.get("hr_pct", 0)), t=round(f.get("temp_c", 0), 1),
                    iso=round(f["isoterma0_m"]) if f.get("isoterma0_m") == f.get("isoterma0_m") and
                    "isoterma0_m" in f else "—")
               for i, f in enumerate(filas) if i % 3 == 0]
        L += _tabla_md(sel, [("hora", "Hora"), ("pp", "Lluvia mm/h"), ("v", "Viento km/h"),
                             ("r", "Ráfaga km/h"), ("hr", "HR %"), ("t", "T °C"), ("iso", "Isoterma 0 °C m")])
        L += ["", "## Avisos", ""] + [f"- {a}" for a in avisos]
        res.reporte_md = "\n".join(L)
        return res


# =============================================================================
@registrar
class AluvionPronostico(Motor):
    id = "aluvion_pronostico"
    titulo = "Pronóstico de aluvión post-incendio (hora a hora)"
    naturaleza = "modelo"
    referencias = [
        'Staley, D.M. et al. (2017). Geomorphology 278: 149–162 (modelo M1 aplicado a la lluvia pronosticada).',
        'Pronóstico meteorológico horario de Open-Meteo; la incertidumbre del pronóstico se traslada al resultado.',
        'Coeficientes del modelo M1 calibrados en el oeste de EE. UU.; su uso en Chile no está calibrado localmente.',
    ]
    grupo = "Aluviones e inundaciones"
    descripcion = ("Probabilidad de flujo de detritos por quebrada para cada hora del pronóstico "
                   "(modelo M1 USGS con la lluvia pronosticada; la isoterma 0 °C reduce el área que "
                   "recibe lluvia en lugar de nieve). Genera un semáforo animable y la primera hora en "
                   "que cada edificio queda en zona de impacto.")
    insumos = [
        Insumo("dem", "Modelo digital de elevación", "base", "raster", "copernicus_dem"),
        Insumo("dnbr", "Severidad del incendio (dNBR)", "amenaza", "raster", "sentinel2_dnbr",
               opciones_defecto=dict(pre="2023-12-01/2024-02-01", post="2024-02-06/2024-04-15"),
               opciones_titulos=dict(pre="Fechas ANTES del incendio (AAAA-MM-DD/AAAA-MM-DD)",
                                     post="Fechas DESPUÉS del incendio (AAAA-MM-DD/AAAA-MM-DD)")),
        insumo_meteo(),
        Insumo("agua", "Lagos y embalses", "base", "vector", "osm_agua", requerido=False),
        Insumo("exposicion", "Elementos expuestos", "exposicion", "vector", "exposicion_auto",
               requerido=False),
    ]
    parametros = [
        Parametro("fraccion_15min", "Fracción de la lluvia horaria que cae en los 15 min más intensos",
                  "float", 0.5, 0.25, 1.0, ayuda="Supuesto: los pronósticos son horarios."),
        Parametro("descenso_nieve_m", "Cota de nieve bajo la isoterma 0 °C (m)", "float", 300.0, 0, 1000),
        Parametro("min_quemado", "Fracción quemada mínima de la cuenca para aplicar el modelo", "float",
                  0.10, 0.0, 1.0),
        Parametro("kf", "Erodabilidad del suelo KF", "float", 0.25, 0.0, 1.0),
        Parametro("area_cauce_km2", "Área mínima de cuenca para cauce (km²)", "float", 0.05, 0.005, 5),
        Parametro("area_max_km2", "Área máxima de validez del modelo (km²)", "float", 8.0, 0.5, 100),
        Parametro("p_umbral", "Probabilidad para declarar cauce peligroso", "float", 0.5, 0.05, 0.99),
        Parametro("hand_max_m", "Altura máxima sobre el cauce (HAND, m)", "float", 5.0, 0.5, 30),
        Parametro("radio_abanico_m", "Radio del abanico de descarga (m)", "float", 200.0, 0, 2000),
    ]

    def ejecutar(self, ctx, salida):
        g = ctx.grilla
        P = {**self.parametros_por_defecto(), **ctx.params}
        prep = preparar_cuencas(ctx, P)
        dem, red, cauce = prep["dem"], prep["red"], prep["cauce"]
        cap_met = ctx.obtener("meteo")
        met = cap_met.datos
        salida.capas.append(cap_met)                 # lluvia horaria animable junto al semáforo
        salida.archivos["meteo"] = f"{cap_met.ruta}|layername={cap_met.capa}"
        ctx.progreso(70)
        aplica = cauce & (prep["area_km2"] <= P["area_max_km2"]) & \
            (np.nan_to_num(prep["frac_quemada"]) >= P["min_quemado"])
        idx_c = np.nonzero(aplica)[0]
        ctx.log(f"Pronóstico hora a hora: {met.n_horas} h, {len(idx_c)} celdas de cauce en cuencas quemadas")

        # fracción de cada cuenca bajo la cota de nieve (por valor de isoterma, en pasos de 100 m)
        iso = met.media_area("freezing_level_height") if "freezing_level_height" in met.datos else \
            np.full(met.n_horas, np.inf)
        cota_nieve = np.round((iso - P["descenso_nieve_m"]) / 100.0) * 100.0
        zmax = float(np.nanmax(dem))
        frac_lluvia = {}
        area0 = np.where(np.isfinite(red.lleno.ravel()), red.area_celda, 0.0)
        for c in sorted(set(cota_nieve[np.isfinite(cota_nieve)].tolist())):
            if c >= zmax:
                continue
            bajo = (np.nan_to_num(dem.ravel(), nan=-1e9) <= c).astype(float) * area0
            acc = acumular(red.orden, red.abajo, sumas={"b": bajo})
            with np.errstate(invalid="ignore", divide="ignore"):
                frac_lluvia[c] = (acc["b"] / red.area_m2)[idx_c]

        p_h = np.zeros((met.n_horas, len(idx_c)), "float32")
        r15_h = np.zeros_like(p_h)
        primera = np.full(g.forma, np.nan, "float32")
        n_crit, n_salidas = [], []
        for h in range(met.n_horas):
            pp = met.campo("precipitation", h, g).ravel()[idx_c]
            r15 = r15_desde_horaria(np.maximum(pp, 0), P["fraccion_15min"])
            c = cota_nieve[h]
            if np.isfinite(c) and c < zmax:
                r15 = r15 * np.nan_to_num(frac_lluvia[c], nan=1.0)
            r15_h[h] = r15
            p = prob_m1(prep["x1"][idx_c], prep["x2"][idx_c], P["kf"], r15)
            p[r15 <= 0] = 0.0
            p_h[h] = p
            p_full = np.zeros(dem.size)
            p_full[idx_c] = p
            if (p >= P["p_umbral"]).any():
                z, ns = zona_impacto(p_full, prep, P, g)
                primera[z & np.isnan(primera)] = h
            else:
                ns = 0
            n_crit.append(int((p >= P["p_umbral"]).sum()))
            n_salidas.append(ns)
            if h % 6 == 0:
                ctx.verificar_cancelacion()
                ctx.progreso(70 + int(15 * h / max(met.n_horas, 1)))

        p_max = np.full(dem.size, np.nan, "float32")
        p_max[idx_c] = p_h.max(axis=0)
        h_max = np.full(dem.size, np.nan, "float32")
        h_max[idx_c] = np.where(p_h.max(axis=0) > 0, p_h.argmax(axis=0), np.nan)
        salida.raster("dem", dem, "Elevación", "m", "elevacion", categoria="base")
        salida.raster("prob_max_pronostico", p_max, "Probabilidad máxima de aluvión en el período",
                      "probabilidad", "probabilidad")
        salida.raster("hora_primer_impacto", primera, "Horas desde el inicio hasta que la celda queda "
                      "en zona de impacto", "h", "hand")

        # ------------------------------------------------ tramos: estático + horario (animable)
        pos = {int(i): k for k, i in enumerate(idx_c)}
        estaticos, horarios = [], []
        for sid, (camino, sal) in enumerate(segmentos_cauce(cauce, red.abajo)):
            k = pos.get(int(sal))
            if k is None:
                continue
            serie = p_h[:, k]
            pm = float(serie.max())
            if pm < 0.05:
                continue
            ln = ogr.Geometry(ogr.wkbLineString)
            for i in camino:
                ln.AddPoint_2D(*g.xy_centro(i))
            hm = int(serie.argmax())
            estaticos.append(dict(tramo=sid, area_km2=round(float(prep["area_km2"][sal]), 4),
                                  melton=round(float(prep["melton"][sal]), 3),
                                  clase_melton=clase_melton(prep["melton"][sal]),
                                  frac_quemada=round(float(prep["frac_quemada"][sal]), 3),
                                  p_max=round(pm, 3), nivel_max=nivel(pm), hora_max=met.horas[hm],
                                  geometria=ln))
            for h in range(met.n_horas):
                horarios.append(dict(tramo=sid, hora=met.horas[h],
                                     hora_local=met.horas[h].strftime("%Y-%m-%d %H:%M"), r15_mm=round(float(r15_h[h, k]), 2),
                                     p=round(float(serie[h]), 3), nivel=nivel(float(serie[h])),
                                     geometria=ln.Clone()))
        if estaticos:
            salida.vector("cauces", estaticos, "Quebradas: probabilidad máxima en el período")
            salida.vector("cauces_horario", horarios, "Semáforo horario de quebradas (animable)",
                          descripcion="Una entidad por tramo y hora; campo 'hora' para el Controlador Temporal")
        ctx.progreso(90)

        # ------------------------------------------------ exposición
        if np.isfinite(primera).any():
            evaluar_poblacion(ctx, salida, {"pronostico": np.isfinite(primera)},
                              {"pronostico": "Zona de impacto pronosticada (72 h)"})
        expo = None
        cap_exp = ctx.obtener_opcional("exposicion")
        if cap_exp is not None and np.isfinite(primera).any():
            horas_arr = np.empty(g.forma, dtype=object)
            horas_arr[:] = None
            ok = np.isfinite(primera)
            horas_arr[ok] = [met.horas[int(x)] for x in primera[ok]]
            expo = evaluar_exposicion(ctx, salida, cap_exp, {"pronostico": ok},
                                      atributos={"hora_impacto": horas_arr, "horas_desde_inicio": primera})

        # ------------------------------------------------ resumen y reporte
        pp_area = np.nanmax(met.datos["precipitation"], axis=0)
        linea = []
        for h in range(met.n_horas):
            linea.append(dict(hora=met.horas[h], lluvia_max_mm=round(float(pp_area[h]), 1),
                              isoterma_m=None if not np.isfinite(iso[h]) else round(float(iso[h])),
                              quebradas_criticas=n_crit[h], salidas=n_salidas[h],
                              celdas_en_zona=int(((primera <= h) & np.isfinite(primera)).sum())))
        pico = int(np.argmax(n_crit)) if n_crit else 0
        resumen = dict(periodo=[met.horas[0].isoformat(), met.horas[-1].isoformat()], modo=met.modo,
                       celdas_cauce_evaluadas=int(len(idx_c)),
                       tramos_con_probabilidad=len(estaticos),
                       tramos_por_nivel_max={n: sum(1 for e in estaticos if e["nivel_max"] == n)
                                             for _, n in NIVELES},
                       hora_pico=met.horas[pico].isoformat(), quebradas_criticas_pico=n_crit[pico],
                       lluvia_max_1h_mm=round(float(np.nanmax(pp_area)), 1),
                       expuestos=(expo["por_zona"].get("pronostico") if expo else None),
                       primera_hora_critica=(met.horas[int(np.argmax(np.array(n_crit) > 0))].isoformat()
                                             if any(n_crit) else None))
        avisos = [f"Intensidad de 15 min estimada como {P['fraccion_15min']:g} × lluvia horaria (supuesto).",
                  "Modelo M1 calibrado en EE.UU.; aplicado solo a cuencas con al menos "
                  f"{P['min_quemado'] * 100:.0f} % quemado.",
                  "Escenario basado en pronóstico: no es una alerta oficial (SENAPRED / DMC)."]
        if met.modo == "observado":
            avisos.append("Datos observados de reanálisis ERA5 (~25 km): subestiman la lluvia intensa local.")
        res = Resultado(self.id, resumen=resumen, avisos=avisos)
        L = [f"# {self.titulo}", "",
             f"- Período: {met.horas[0]:%Y-%m-%d %H:%M} → {met.horas[-1]:%Y-%m-%d %H:%M} ({met.fuente})",
             f"- Lluvia máxima en 1 h: **{resumen['lluvia_max_1h_mm']} mm**",
             f"- Tramos con probabilidad ≥ 0,05 en algún momento: {len(estaticos)} "
             f"(rojo {resumen['tramos_por_nivel_max']['rojo']}, naranjo {resumen['tramos_por_nivel_max']['naranjo']}, "
             f"amarillo {resumen['tramos_por_nivel_max']['amarillo']})",
             f"- Primera hora con quebradas críticas (P ≥ {P['p_umbral']}): "
             f"**{resumen['primera_hora_critica'] or 'ninguna'}**; pico: {resumen['hora_pico']} "
             f"con {resumen['quebradas_criticas_pico']} celdas de cauce críticas"]
        if expo:
            L.append("- Elementos en zona de impacto en el período: " +
                     (", ".join(f"{t}: {n}" for t, n in (resumen["expuestos"] or {}).items()) or "0"))
        L += ["", "## Línea de tiempo (horas con lluvia o quebradas críticas)", ""]
        sel = [dict(hora=etiqueta(x["hora"]), ll=x["lluvia_max_mm"],
                    iso=x["isoterma_m"] if x["isoterma_m"] is not None else "—",
                    qc=x["quebradas_criticas"], ed=x["celdas_en_zona"])
               for x in linea if x["lluvia_max_mm"] >= 0.5 or x["quebradas_criticas"]]
        L += _tabla_md(sel, [("hora", "Hora"), ("ll", "Lluvia máx. mm/h"), ("iso", "Isoterma 0 °C m"),
                             ("qc", "Celdas de cauce críticas"), ("ed", "Celdas en zona (acum.)")]) \
            if sel else ["Sin lluvia relevante en el período."]
        L += ["", "## Avisos", ""] + [f"- {a}" for a in avisos] + ["", f"> {self.advertencia}"]
        res.reporte_md = "\n".join(L)
        return res
