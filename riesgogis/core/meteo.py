# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Módulo meteorológico común: pronóstico (hasta 16 días), pronósticos pasados y
observación reanalizada desde Open-Meteo, para una malla de puntos sobre el área, e
interpolación horaria a la grilla de análisis.

Variables horarias: temperatura (°C), humedad relativa (%), precipitación (mm/h),
viento y ráfaga a 10 m (km/h), dirección del viento (°) e isoterma 0 °C (m s.n.m.).

Uso comercial: Open-Meteo exige plan con clave de API (parámetro `apikey`)."""
import math
import os
import urllib.parse
from datetime import datetime, timedelta, timezone

import numpy as np

from .red import http_json

URLS = {
    "pronostico": "https://api.open-meteo.com/v1/forecast",
    "historico": "https://historical-forecast-api.open-meteo.com/v1/forecast",
    "observado": "https://archive-api.open-meteo.com/v1/archive",
}
URLS_PAGO = {"pronostico": "https://customer-api.open-meteo.com/v1/forecast"}
VARIABLES = ("temperature_2m", "relative_humidity_2m", "precipitation", "wind_speed_10m",
             "wind_gusts_10m", "wind_direction_10m", "freezing_level_height")
NOMBRES = {"temperature_2m": "temp_c", "relative_humidity_2m": "hr_pct",
           "precipitation": "pp_mm", "wind_speed_10m": "viento_kmh",
           "wind_gusts_10m": "rafaga_kmh", "wind_direction_10m": "viento_dir",
           "freezing_level_height": "isoterma0_m"}


class Meteo:
    """Series horarias en una malla de puntos. datos[var] -> array (n_puntos, n_horas)."""

    def __init__(self, lon, lat, horas, datos, fuente, modo, utc_offset_s):
        self.lon = np.asarray(lon, float)
        self.lat = np.asarray(lat, float)
        self.horas = horas                    # lista de datetime con zona horaria
        self.datos = datos
        self.fuente = fuente
        self.modo = modo
        self.utc_offset_s = utc_offset_s
        self._pesos = {}

    @property
    def n_horas(self):
        return len(self.horas)

    def media_area(self, var):
        return np.nanmean(self.datos[var], axis=0)

    def pesos_idw(self, grilla, potencia=2.0):
        """Pesos de interpolación (n_celdas, n_puntos) por distancia inversa."""
        clave = (grilla.epsg, grilla.x0, grilla.y1, grilla.res, grilla.ancho, grilla.alto)
        if clave not in self._pesos:
            from osgeo import osr
            src = osr.SpatialReference()
            src.ImportFromEPSG(4326)
            src.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
            dst = osr.SpatialReference()
            dst.ImportFromEPSG(grilla.epsg)
            dst.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
            ct = osr.CoordinateTransformation(src, dst)
            px, py = zip(*[ct.TransformPoint(float(x), float(y))[:2] for x, y in zip(self.lon, self.lat)])
            px, py = np.array(px), np.array(py)
            # pesos a resolución gruesa (cada ~1 km) y luego se expanden: la meteo es suave
            paso = max(1, int(1000 // grilla.res))
            ys = grilla.y1 - (np.arange(0, grilla.alto, paso) + 0.5) * grilla.res
            xs = grilla.x0 + (np.arange(0, grilla.ancho, paso) + 0.5) * grilla.res
            X, Y = np.meshgrid(xs, ys)
            d = np.hypot(X.ravel()[:, None] - px[None, :], Y.ravel()[:, None] - py[None, :])
            w = 1.0 / np.maximum(d, 1.0) ** potencia
            w /= w.sum(axis=1, keepdims=True)
            self._pesos[clave] = (w, X.shape, paso)
        return self._pesos[clave]

    def campo(self, var, i_hora, grilla):
        """Valor interpolado de `var` en la hora i sobre toda la grilla (array 2D)."""
        w, forma, paso = self.pesos_idw(grilla)
        v = np.nan_to_num(self.datos[var][:, i_hora], nan=np.nanmean(self.datos[var][:, i_hora]))
        g = (w @ v).reshape(forma)
        g = np.repeat(np.repeat(g, paso, axis=0), paso, axis=1)
        return g[:grilla.alto, :grilla.ancho].astype("float32")

    def resumen_horario(self):
        """Lista de dicts por hora con la media del área (para tablas y gráficos)."""
        filas = []
        for i, h in enumerate(self.horas):
            f = {"hora": h}
            for var, nom in NOMBRES.items():
                if var in self.datos:
                    col = self.datos[var][:, i]
                    f[nom] = float(np.nanmax(col)) if var == "precipitation" else float(np.nanmean(col))
            filas.append(f)
        return filas


def malla_puntos(aoi_ll, espaciado_km=8.0, max_lado=6):
    w, s, e, n = aoi_ll
    lat0 = math.radians((s + n) / 2)
    ancho_km = (e - w) * 111.32 * math.cos(lat0)
    alto_km = (n - s) * 110.57
    nx = min(max_lado, max(2, int(math.ceil(ancho_km / espaciado_km)) + 1))
    ny = min(max_lado, max(2, int(math.ceil(alto_km / espaciado_km)) + 1))
    lons = np.linspace(w, e, nx)
    lats = np.linspace(s, n, ny)
    L, A = np.meshgrid(lons, lats)
    return L.ravel(), A.ravel()


def url_consulta(aoi_ll, modo="pronostico", dias=3, inicio=None, fin=None, apikey=None,
                 espaciado_km=8.0, url=None):
    """URL exacta que consulta RiesgoGIS (útil para descargar la respuesta en otro equipo
    y usarla luego con la opción `archivo_json`)."""
    return descargar(aoi_ll, modo, dias, inicio, fin, apikey, espaciado_km, url=url, solo_url=True)


def descargar(aoi_ll, modo="pronostico", dias=3, inicio=None, fin=None, apikey=None,
              espaciado_km=8.0, log=None, url=None, archivo_json=None, solo_url=False):
    if modo not in URLS:
        raise ValueError(f"modo debe ser uno de {sorted(URLS)}")
    lon, lat = malla_puntos(aoi_ll, espaciado_km)
    vars_ = list(VARIABLES)
    if modo == "observado":                       # el archivo ERA5 no trae isoterma 0 °C
        vars_.remove("freezing_level_height")
    q = {"latitude": ",".join(f"{x:.4f}" for x in lat),
         "longitude": ",".join(f"{x:.4f}" for x in lon),
         "hourly": ",".join(vars_), "timezone": "auto",
         "wind_speed_unit": "kmh", "precipitation_unit": "mm"}
    if modo == "pronostico":
        q["forecast_days"] = int(dias)
    else:
        if not (inicio and fin) and not archivo_json:
            raise ValueError("Para modo histórico/observado indique fecha de inicio y fin (AAAA-MM-DD)")
        q["start_date"], q["end_date"] = inicio or "", fin or ""
    # RIESGOGIS_OPENMETEO_URL permite usar un Open-Meteo propio (self-hosted) o de pruebas
    base = url or os.environ.get("RIESGOGIS_OPENMETEO_URL") or \
        (URLS_PAGO.get(modo, URLS[modo]) if apikey else URLS[modo])
    if apikey:
        q["apikey"] = apikey
    consulta = base + "?" + urllib.parse.urlencode(q)
    if solo_url:
        return consulta
    if archivo_json:
        import json
        with open(archivo_json, encoding="utf-8") as fh:
            r = json.load(fh)
    else:
        r = http_json(consulta, timeout=120, reintentos=3, log=log)
    if isinstance(r, dict) and r.get("error"):
        raise RuntimeError(f"Open-Meteo: {r.get('reason')}")
    lista = r if isinstance(r, list) else [r]
    if archivo_json:                      # la malla es la del archivo, no la recalculada
        lon = np.array([p.get("longitude") for p in lista], float)
        lat = np.array([p.get("latitude") for p in lista], float)
        vars_ = [v for v in VARIABLES if v in lista[0].get("hourly", {})]
    off = int(lista[0].get("utc_offset_seconds", 0))
    tz = timezone(timedelta(seconds=off))
    horas = [datetime.fromisoformat(t).replace(tzinfo=tz) for t in lista[0]["hourly"]["time"]]
    datos = {}
    for v in vars_:
        filas = []
        for p in lista:
            serie = p["hourly"].get(v)
            filas.append([np.nan if x is None else float(x) for x in serie] if serie else [np.nan] * len(horas))
        datos[v] = np.array(filas, dtype=float)
    modelo = lista[0].get("hourly_units", {}) and "best_match"
    return Meteo(lon, lat, horas, datos, f"Open-Meteo ({modo}, {modelo})", modo, off)


# ---------------------------------------------------------------------- índices
def regla_30(temp, hr, viento):
    """Regla 30-30-30 usada en Chile para condiciones críticas de incendio:
    temperatura > 30 °C, humedad < 30 % y viento > 30 km/h."""
    return (temp > 30) & (hr < 30) & (viento > 30)


def r15_desde_horaria(pp_hora, fraccion=0.5):
    """Intensidad máxima de 15 min (mm) estimada desde la precipitación horaria.
    Supuesto: los 15 min más intensos concentran `fraccion` de la lluvia de la hora."""
    return np.asarray(pp_hora) * fraccion
