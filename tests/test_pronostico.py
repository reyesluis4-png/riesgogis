# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
"""Prueba sin red de los motores de pronóstico con un Open-Meteo simulado:
una tormenta de 6 h (hasta 30 mm/h) con isoterma alta y luego un frente frío con
isoterma baja (la lluvia cae como nieve en las partes altas).
    python tests/test_pronostico.py [carpeta]"""
import json
import os
import sys
import tempfile
import threading
import urllib.parse
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))
from riesgogis.core import ejecutar  # noqa: E402
from sinteticos import AOI, crear_base as preparar  # noqa: E402

H = 72


def serie(var, ip):
    t0 = 10
    out = []
    for h in range(H):
        if var == "precipitation":
            v = 30.0 * np.exp(-((h - (t0 + 3)) / 2.0) ** 2) if t0 <= h < t0 + 8 else 0.0
            v += 12.0 if 40 <= h < 44 else 0.0                  # segundo evento, frío
            v *= 1 + 0.05 * ip
        elif var == "freezing_level_height":
            v = 2500.0 if h < 30 else 150.0                     # frente frío: isoterma bajo las cumbres
        elif var == "temperature_2m":
            v = 33.0 if 60 <= h < 64 else 18 + 10 * np.sin((h % 24 - 9) / 24 * 2 * np.pi)
        elif var == "relative_humidity_2m":
            v = 25.0 if 60 <= h < 64 else 70.0
        elif var in ("wind_speed_10m", "wind_gusts_10m"):
            v = 35.0 if 60 <= h < 64 else 12.0
        else:
            v = 200.0
        out.append(round(float(v), 2))
    return out


class Srv(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):  # noqa: N802
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(self.path).query))
        lats = q["latitude"].split(",")
        lons = q["longitude"].split(",")
        t0 = datetime(2024, 6, 12, 0, 0)
        horas = [(t0 + timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M") for h in range(H)]
        res = []
        for i, (la, lo) in enumerate(zip(lats, lons)):
            hourly = {"time": horas}
            for v in q["hourly"].split(","):
                hourly[v] = serie(v, i)
            res.append({"latitude": float(la), "longitude": float(lo), "utc_offset_seconds": -14400,
                        "hourly": hourly, "hourly_units": {"precipitation": "mm"}})
        body = json.dumps(res if len(res) > 1 else res[0]).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)


def main():
    tmp = sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp()
    os.makedirs(tmp, exist_ok=True)
    preparar(tmp)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Srv)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_port}/v1/forecast"
    meteo = {"adaptador": "open_meteo", "url": url, "modo": "pronostico", "dias": 3}
    exp = {"adaptador": "vector_local", "ruta": f"{tmp}/edificios.gpkg", "capa": "edificios"}

    r = ejecutar("condiciones_72h", AOI, f"{tmp}/cond", fuentes={"meteo": meteo, "humedad": "ninguna"},
                 log=lambda m: None)
    s = r.resumen
    assert s["horas"] == H and s["horas_regla_30"] == 4, s
    assert 30 <= s["lluvia_max_1h_mm"] <= 45, s
    print("OK condiciones_72h:", {k: s[k] for k in ("lluvia_total_max_mm", "horas_regla_30", "isoterma0_min_m")})

    r = ejecutar("aluvion_pronostico", AOI, f"{tmp}/pron",
                 fuentes={"dem": f"{tmp}/dem.tif", "dnbr": f"{tmp}/dnbr.tif", "meteo": meteo,
                          "agua": "ninguna", "exposicion": exp}, log=lambda m: None)
    s = r.resumen
    print("OK aluvion_pronostico:", json.dumps({k: s[k] for k in (
        "tramos_con_probabilidad", "tramos_por_nivel_max", "primera_hora_critica", "hora_pico",
        "quebradas_criticas_pico", "expuestos")}, ensure_ascii=False))
    assert s["tramos_con_probabilidad"] > 0 and s["primera_hora_critica"], s
    hp = datetime.fromisoformat(s["hora_pico"])
    assert 10 <= hp.hour <= 16 and hp.day == 12, "el pico debe coincidir con la tormenta"
    # el segundo evento (frío) debe dar menos quebradas críticas que el primero, por la nieve
    from osgeo import ogr
    ds = ogr.Open(f"{tmp}/pron/resultados.gpkg")
    lyr = ds.GetLayerByName("cauces_horario")
    assert lyr.GetLayerDefn().GetFieldDefn(lyr.GetLayerDefn().GetFieldIndex("hora")).GetType() == ogr.OFTDateTime
    crit = {}
    for f in lyr:
        if f.GetField("p") >= 0.5:
            h = f.GetFieldAsDateTime("hora")
            crit[(h[2], h[3])] = crit.get((h[2], h[3]), 0) + 1
    ev1 = sum(v for (d, h), v in crit.items() if d == 12)
    ev2 = sum(v for (d, h), v in crit.items() if d == 13 and 16 <= h < 20)
    print(f"   tramos-hora críticos: tormenta cálida {ev1}, frente frío {ev2}")
    assert ev1 > ev2, "la isoterma baja debería reducir la respuesta del segundo evento"
    e = ds.GetLayerByName("exposicion")
    if e is not None and e.GetFeatureCount():
        f = e.GetNextFeature()
        assert f.GetFieldIndex("hora_impacto") >= 0
        print("   edificios en zona:", e.GetFeatureCount(), "primer impacto:", f.GetField("hora_impacto"))
    srv.shutdown()
    print("TODAS LAS PRUEBAS DE PRONÓSTICO OK")


def test_todo(tmp_path, monkeypatch):
    """Ejecuta la batería completa del módulo en una carpeta temporal (pytest)."""
    monkeypatch.setattr(sys, "argv", ["pytest", str(tmp_path)])
    main()


if __name__ == "__main__":
    main()
