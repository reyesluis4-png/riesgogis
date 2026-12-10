# SPDX-License-Identifier: GPL-3.0-or-later
"""Propagación de incendios (Kitral) sin red: ecuaciones, equivalencias CONAF, elipse,
cortafuego, orden completa, calibración, focos FIRMS, reinicio y conjunto."""
import os
from datetime import timedelta, timezone

import numpy as np
import pytest
from osgeo import gdal, ogr

from sinteticos import EPSG_UTM, X0, Y0, focos_csv, raster
from riesgogis.core.fuego import (AGUA, COD, KITRAL, URBANO, VientoRelieve, excentricidad, factor_pendiente,
                                  kitral_de_conaf, propagar, velocidad_frontal)
from riesgogis.core.pipeline import ejecutar

PCH1 = KITRAL[COD["PCH1"]][2]
silencio = dict(log=lambda m: None)


def test_ecuaciones():
    calmo, viento, humedo = (velocidad_frontal(PCH1, 30, 30, 0), velocidad_frontal(PCH1, 30, 30, 30),
                             velocidad_frontal(PCH1, 80, 15, 30))
    assert viento > 3 * calmo and humedo < viento / 2
    assert factor_pendiente(30) > 1.5 > factor_pendiente(0) > factor_pendiente(-30)
    assert velocidad_frontal(PCH1, 30, 30, 20) > velocidad_frontal(KITRAL[COD["PL10"]][2], 30, 30, 20)
    assert abs(excentricidad(0)[1] - 1) < 1e-9 and excentricidad(40)[1] > 2


@pytest.mark.parametrize("args, esperado", [
    (("Bosques", "Plantación", "Adulta", "No Aplica", "", "Eucalyptus globulus"), "PL10"),
    (("Bosques", "Plantación", "Adulta", "No Aplica", "", "Pinus radiata"), "PL04"),
    (("Bosques", "Plantación", "Joven", "No Aplica", "", "Pinus radiata"), "PL02"),
    (("Bosques", "Bosque Nativo", "Renoval", "Denso", "Esclerófilo", ""), "MT07"),
    (("Bosques", "Bosque Nativo", "Adulto", "Semidenso", "Esclerófilo", ""), "BN04"),
    (("Bosques", "Bosque Nativo", "Adulto", "Abierto", "Palma chilena", ""), "BN05"),
    (("Praderas y Matorrales", "Matorral Arborescente", "No Aplica", "Semidenso", "", ""), "MT01"),
    (("Praderas y Matorrales", "Matorral con Suculentas", "No Aplica", "Abierto", "", ""), "MT02"),
    (("Praderas y Matorrales", "Praderas", "Praderas Anuales", "No Aplica", "", ""), "PCH1"),
    (("Terrenos Agrícolas", "Rotación Cultivo-Pradera", "No Aplica", "No Aplica", "", ""), "PCH2"),
    (("Terrenos Agrícolas", "Terreno de Uso Agrícola", "No Aplica", "No Aplica", "", ""), "PCH5"),
])
def test_equivalencias_conaf(args, esperado):
    assert kitral_de_conaf(*args) == COD[esperado]


def test_no_combustibles():
    assert kitral_de_conaf("Áreas Urbanas e Industriales", "Ciudades, Pueblos, Zonas Industriales") == URBANO
    assert kitral_de_conaf("Cuerpos de Agua", "Lagos, Lagunas, Embalses, Tranques") == AGUA


CLIMA_SUR = [dict(hr=30.0, temp=30.0, v=25.0, dir_desde=180.0)] * 10


def test_elipse_y_cortafuego():
    """Pastizal plano con viento del sur: la cabeza va al norte a la velocidad frontal; una franja
    de agua de 3 celdas detiene el fuego."""
    n = 161
    coef = np.full((n, n), PCH1)
    t, _ = propagar(coef, np.zeros((n, n)), 30.0, [(80, 80)], CLIMA_SUR, 300)
    esperado = 1500 / float(velocidad_frontal(PCH1, 30, 30, 25, 0))
    assert abs(t[30, 80] - esperado) / esperado < 0.08
    assert t[100, 80] > t[80, 100] > t[60, 80], "la cola debe ser más lenta que el flanco y este que la cabeza"
    coef[60:63, :] = 0
    t2, _ = propagar(coef, np.zeros((n, n)), 30.0, [(80, 80)], CLIMA_SUR, 300)
    assert not np.isfinite(t2[40, 80])


def test_viento_relieve_loma():
    """MicroMet: barlovento y cumbre se aceleran, sotavento se frena."""
    y, x = np.mgrid[0:101, 0:101]
    z = 300 * np.exp(-((x - 50) ** 2 + (y - 50) ** 2) / (2 * 12 ** 2))
    v, _ = VientoRelieve(z, 30, escala_m=300).campo(20, 180)
    assert v[62, 50] > 24 and v[50, 50] > 22 and v[38, 50] < 18 and abs(v[5, 5] - 20) < 1
    coef = np.full(z.shape, PCH1)
    t, _ = propagar(coef, z, 30.0, [(80, 50)], CLIMA_SUR, 200, relieve=VientoRelieve(z, 30))
    assert np.isfinite(t).sum() > 100


def test_orden_completa_y_calibracion(fuego, tmp_path):
    p = dict(ignicion=fuego["ignicion"], inicio="2024-02-02 14:30", duracion_h=3)
    s = ejecutar("propagacion_incendio", fuego["aoi"], f"{tmp_path}/r1", res=30, fuentes=fuego["fuentes"], params=p,
                 **silencio).resumen
    assert s["area_ha"] > 50 and s["combustibles_ha"].get("PCH1", 0) > 0
    assert "PL10" not in s["combustibles_ha"], "la franja de agua debía detener el fuego"
    t = gdal.Open(f"{tmp_path}/r1/llegada_fuego.tif").ReadAsArray()
    fil, col = np.unravel_index(np.argmin(np.where(np.isfinite(t), t, np.inf)), t.shape)
    assert np.nanmin(t) == 0 and np.nanmin(t[fil - 20:fil - 18, col]) < np.nanmin(t[fil + 18:fil + 20, col])
    assert ogr.Open(f"{tmp_path}/r1/resultados.gpkg").GetLayerByName("frente_fuego").GetFeatureCount() >= 4
    av = gdal.Open(f"{tmp_path}/r1/avance_fuego.tif")
    assert av.RasterCount == 3 and av.GetRasterBand(3).GetDescription().startswith("Velocidad")
    este, norte, vel = av.ReadAsArray()
    m = np.isfinite(norte)
    assert m.sum() > 0.9 * np.isfinite(t).sum()
    assert (norte[fil - 10:fil - 4, col] > 0).all(), "al norte de la ignición el frente avanza hacia el norte"
    assert (norte[fil + 4:fil + 10, col] < 0).all(), "al sur, el fuego en retroceso avanza hacia el sur"
    assert np.allclose(np.hypot(este[m], norte[m]), vel[m], rtol=1e-4)
    # cicatriz sintética = lo simulado a 2 h: la calibración debe elegir factor ~1 y viento medio
    src = gdal.Open(f"{tmp_path}/r1/llegada_fuego.tif")
    cic = raster(f"{tmp_path}/cicatriz.tif", np.where(np.isfinite(t) & (t <= 120), 0.5, 0.0), src.GetGeoTransform(),
                 EPSG_UTM, None)
    s = ejecutar("propagacion_incendio", fuego["aoi"], f"{tmp_path}/r2", res=30,
                 fuentes={**fuego["fuentes"], "cicatriz": cic}, params={**p, "duracion_h": 2, "calibrar": True},
                 **silencio).resumen
    assert s["calibracion"]["factor"] <= 1.5 and s["calibracion"]["viento"] == 0
    assert s["validacion"]["dice"] > 0.8


def test_focos_firms(fuego, tmp_path):
    from riesgogis.core.focos import leer_focos, mascara_focos, pasadas
    from riesgogis.core.grilla import crear_grilla
    F = leer_focos(focos_csv(str(tmp_path)), tz_local=timezone(timedelta(hours=-3)))
    assert len(F) == 19 and F[0]["satelite"] == "NOAA-20" and abs(F[0]["ancho_m"] - 380) < 1
    ps = pasadas(F)
    assert len(ps) == 2 and ps[0][0].hour == 17 and ps[1][2] == "Suomi NPP"
    lo0, la0, lo1, la1 = fuego["aoi"]
    g = crear_grilla((lo0, la0, lo1, la1), EPSG_UTM, 30.0)
    m = mascara_focos([f for f in F if f["t"].hour == 17], g)
    r, c = g.fila_col(X0 + 1800, Y0 + 900)
    assert m[int(r), int(c)], "el interior del anillo de focos debe quedar relleno"
    assert 150 < m.sum() * 0.09 < 400


def test_reinicio_y_conjunto(fuego, tmp_path):
    fuentes = {**fuego["fuentes"], "focos": focos_csv(str(tmp_path))}
    s = ejecutar("propagacion_incendio", fuego["aoi"], f"{tmp_path}/r3", res=30, fuentes=fuentes,
                 params={"reinicio": "2024-02-02 15:00", "duracion_h": 3}, **silencio).resumen
    assert s["ignicion"] is None and s["reinicio"]["focos"] == 16 and s["reinicio"]["pasadas"] == 1
    v = s["validacion_focos"]
    assert len(v) == 1 and v[0]["alcanzados_pct"] == 100.0 and "nueva_acierto_pct" in v[0]
    gp = ogr.Open(f"{tmp_path}/r3/resultados.gpkg")
    assert gp.GetLayerByName("area_observada") and gp.GetLayerByName("ignicion") is None
    assert {f.GetField("estado") for f in gp.GetLayerByName("focos")} == {"usado en el reinicio", "alcanzado a tiempo"}
    txt = open(f"{tmp_path}/r3/reporte.md", encoding="utf-8").read()
    assert "Reinicio con focos satelitales" in txt and "Validación con focos satelitales" in txt
    # conjunto de 10 simulaciones (1 h, para que los miembros difieran)
    s = ejecutar("propagacion_incendio", fuego["aoi"], f"{tmp_path}/r5", res=30, fuentes=fuentes,
                 params={"reinicio": "2024-02-02 15:00", "duracion_h": 1, "conjunto": True}, **silencio).resumen
    c = s["conjunto"]
    assert c["miembros"] == 10 and c["area_p10_ha"] > c["area_p50_ha"] > c["area_p90_ha"]
    p = gdal.Open(f"{tmp_path}/r5/probabilidad_quema.tif").ReadAsArray()
    assert np.nanmax(p) == 1.0 and np.nanmin(p) >= 0.1 - 1e-6
    lt = gdal.Open(f"{tmp_path}/r5/llegada_temprana.tif").ReadAsArray()
    lc = gdal.Open(f"{tmp_path}/r5/llegada_fuego.tif").ReadAsArray()
    ok = np.isfinite(lt) & np.isfinite(lc)
    assert (lt[ok] <= lc[ok] + 1e-3).mean() > 0.95
    assert "Conjunto de simulaciones" in open(f"{tmp_path}/r5/reporte.md", encoding="utf-8").read()


def test_sin_ignicion_ni_reinicio(fuego, tmp_path):
    with pytest.raises(ValueError, match="reinicio"):
        ejecutar("propagacion_incendio", fuego["aoi"], str(tmp_path), res=30, fuentes=fuego["fuentes"],
                 params={"duracion_h": 1}, **silencio)
    assert os.path.isdir(tmp_path)


@pytest.mark.parametrize("v,desde,med_max,p95_max", [(0, 180, 4, 9), (20, 180, 4, 10), (40, 225, 4, 14)])
def test_direccion_avance_contra_solucion_exacta(v, desde, med_max, p95_max):
    """Combustible y terreno homogéneos: el frente es una elipse con foco en la ignición y la
    dirección de avance exacta es r̂ − e·û (e: excentricidad, û: hacia donde sopla el viento)."""
    import math
    from riesgogis.core.fuego import direccion_avance
    n, res = 121, 30.0
    c0 = n // 2
    clima = [dict(hr=30, temp=28, v=v, dir_desde=desde)] * 30
    t, ros = propagar(np.full((n, n), 0.004), np.zeros((n, n)), res, [(c0, c0)], clima, 1e9)
    e = float(excentricidad(v)[0])
    h = math.radians((desde + 180) % 360)
    yy, xx = np.mgrid[0:n, 0:n]
    ex, no = (xx - c0) * res, -(yy - c0) * res
    r = np.hypot(ex, no)
    with np.errstate(invalid="ignore", divide="ignore"):
        gx, gy = ex / r - e * math.sin(h), no / r - e * math.cos(h)
    este, norte, rap = direccion_avance(t, res, ros)
    m = np.isfinite(este) & (r >= 5 * res)
    m[:2] = m[-2:] = False
    m[:, :2] = m[:, -2:] = False
    d = np.degrees(np.arctan2(este, norte) - np.arctan2(gx, gy))
    err = np.abs((d + 180) % 360 - 180)[m]
    assert np.median(err) < med_max and np.percentile(err, 95) < p95_max, (np.median(err), np.percentile(err, 95))
    # velocidad normal al frente: exacta = K(1 − e)/|r̂ − e·û|, con K la velocidad de la cabeza
    K = np.nanmax(np.where(np.isfinite(t) & (t > 0), r / np.where(t > 0, t, 1), 0)[m])
    rel = np.abs(rap[m] / (K * (1 - e) / np.hypot(gx, gy)[m]) - 1)
    assert np.median(rel) < 0.03, np.median(rel)
