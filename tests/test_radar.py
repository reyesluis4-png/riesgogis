# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
"""Prueba sin red del adaptador Sentinel-1 y del motor de inundación observada, con un
catálogo STAC simulado que apunta a GeoTIFF locales (potencia lineal, como el RTC real).
Escenario: referencia seca (2 fechas, órbita 156 descendente) + otra órbita que debe
ignorarse; evento partido en 2 escenas (mosaico); una mancha de inundación en el valle,
un lago permanente y una zona oscura en ladera empinada (debe excluirse).
    python tests/test_radar.py [carpeta]"""
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np
from osgeo import gdal

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))
from riesgogis.core import ejecutar  # noqa: E402
from riesgogis.core.grilla import crear_grilla  # noqa: E402
from sinteticos import AOI, crear_base as preparar  # noqa: E402

ITEMS = []


def tif(ruta, arr, g):
    ds = gdal.GetDriverByName("GTiff").Create(ruta, g.ancho, g.alto, 1, gdal.GDT_Float32)
    ds.SetGeoTransform(g.geotransform)
    ds.SetProjection(g.wkt)
    ds.GetRasterBand(1).SetNoDataValue(-32768)
    ds.GetRasterBand(1).WriteArray(arr.astype("float32"))
    ds = None


def generar(tmp):
    g = crear_grilla(AOI, res=10.0)
    rng = np.random.default_rng(7)
    yy, xx = np.mgrid[0:g.alto, 0:g.ancho]
    dem = gdal.Open(f"{tmp}/dem.tif")
    from riesgogis.core.grilla import leer_en_grilla
    z = leer_en_grilla(f"{tmp}/dem.tif", g)
    base_db = np.full(g.forma, -8.0)
    lago = (xx > g.ancho * 0.62) & (xx < g.ancho * 0.75) & (yy > g.alto * 0.70) & (yy < g.alto * 0.85)
    base_db[lago] = -22.0
    # mancha de inundación en terreno bajo y plano (oeste, junto a la costa)
    inund = (xx > g.ancho * 0.12) & (xx < g.ancho * 0.22) & (yy > g.alto * 0.40) & (yy < g.alto * 0.55)
    # falso positivo: ladera empinada oscura (sombra) en el este
    sombra = (xx > g.ancho * 0.85) & (xx < g.ancho * 0.92) & (yy > g.alto * 0.10) & (yy < g.alto * 0.20)
    def lin(db):
        speckle = rng.gamma(4.0, 1 / 4.0, size=db.shape)       # moteado multiplicativo
        return 10 ** (db / 10) * speckle
    def escena(nombre, db, mitad=None):
        a = lin(db)
        if mitad == "n":
            a[g.alto // 2:, :] = -32768
        elif mitad == "s":
            a[:g.alto // 2, :] = -32768
        a[np.isnan(z)] = -32768
        r = f"{tmp}/{nombre}.tif"
        tif(r, a, g)
        return r
    ev_db = base_db.copy()
    ev_db[inund] = -21.0
    ev_db[sombra] = -21.0
    def item(id_, fecha, orb, sentido, ruta):
        ITEMS.append({"type": "Feature", "id": id_, "properties": {
            "datetime": f"{fecha}T10:04:38Z", "sat:relative_orbit": orb, "sat:orbit_state": sentido},
            "assets": {"vv": {"href": ruta}}})
    item("ev_n", "2024-06-13", 156, "descending", escena("ev_n", ev_db, "n"))
    item("ev_s", "2024-06-13", 156, "descending", escena("ev_s", ev_db, "s"))
    item("r1", "2024-06-01", 156, "descending", escena("r1", base_db))
    item("r2", "2024-05-20", 156, "descending", escena("r2", base_db))
    otra = base_db.copy(); otra[:] = -25                         # si se usara, arruinaría todo
    item("x", "2024-06-03", 18, "ascending", escena("x", otra))
    return inund, sombra, lago, g


class Stac(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        ini, fin = body["datetime"].split("/")
        feats = [i for i in ITEMS if ini[:10] <= i["properties"]["datetime"][:10] <= fin[:10]]
        out = json.dumps({"type": "FeatureCollection", "features": feats}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
        self.wfile.write(out)


def main():
    tmp = sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp()
    os.makedirs(tmp, exist_ok=True)
    preparar(tmp)
    inund, sombra, lago, g = generar(tmp)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Stac)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    sar = {"adaptador": "sentinel1_rtc", "url_stac": f"http://127.0.0.1:{srv.server_port}",
           "firmar": False, "evento": "2024-06-12/2024-06-15", "referencia": "2024-04-15/2024-06-11"}
    agua = {"adaptador": "vector_local", "ruta": f"{tmp}/edificios.gpkg", "capa": "lago"}
    exp = {"adaptador": "vector_local", "ruta": f"{tmp}/edificios.gpkg", "capa": "edificios"}
    r = ejecutar("inundacion_observada", AOI, f"{tmp}/obs", res=20.0,
                 fuentes={"dem": f"{tmp}/dem.tif", "sar": sar, "agua": agua, "exposicion": exp},
                 params={"pendiente_max": 90, "hand_max_m": 1000}, log=lambda m: None)
    s = r.resumen
    print("Sin exclusiones:", json.dumps({k: s[k] for k in ("fecha_evento", "referencia", "orbita", "umbral_agua_db",
                                                          "inundado_km2", "manchas", "agua_permanente_km2")}))
    real_km2 = (inund.sum() + sombra.sum()) * 1e-4
    assert s["referencia"] == ["2024-06-01", "2024-05-20"] and s["orbita"] == 156, s
    assert abs(s["inundado_km2"] - real_km2) / real_km2 < 0.15, (s["inundado_km2"], real_km2)
    assert s["agua_permanente_km2"] > 0.5 * lago.sum() * 1e-4
    r2 = ejecutar("inundacion_observada", AOI, f"{tmp}/obs2", res=20.0,
                  fuentes={"dem": f"{tmp}/dem.tif", "sar": sar, "agua": agua, "exposicion": exp},
                  log=lambda m: None)
    s2 = r2.resumen
    print("Con exclusiones por pendiente/HAND:", json.dumps({k: s2[k] for k in (
        "inundado_km2", "excluido_pendiente_km2", "excluido_hand_km2", "expuestos")}, ensure_ascii=False))
    assert s2["excluido_pendiente_km2"] + s2["excluido_hand_km2"] > 0.5 * sombra.sum() * 1e-4
    assert s2["inundado_km2"] < s["inundado_km2"]
    print("Validación HAND:", s2["validacion_hand"])
    srv.shutdown()
    print("TODAS LAS PRUEBAS DE RADAR OK")


def test_todo(tmp_path, monkeypatch):
    """Ejecuta la batería completa del módulo en una carpeta temporal (pytest)."""
    monkeypatch.setattr(sys, "argv", ["pytest", str(tmp_path)])
    main()


if __name__ == "__main__":
    main()
