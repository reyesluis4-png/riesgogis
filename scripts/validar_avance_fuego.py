# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Validación de la dirección de avance del fuego contra la solución exacta.

Con combustible y terreno homogéneos y viento constante, el modelo de RiesgoGIS (Kitral con
elipse de viento) avanza en cada dirección θ a V(θ) = K(1 − e)/(1 − e·cos(θ − θv)). La hora de
llegada es entonces t = r(1 − e·cos(θ − θv))/(K(1 − e)) y su gradiente, la dirección exacta de
avance del frente, es proporcional a r̂ − e·û (û: hacia donde sopla el viento). La velocidad
normal al frente es K(1 − e)/|r̂ − e·û|.

El script simula tres casos, calcula la dirección de avance con `direccion_avance` y la
compara celda a celda con la exacta. Escribe docs/validacion/avance_fuego.md y una figura.

    python3 scripts/validar_avance_fuego.py            (requiere numpy, GDAL y matplotlib)
"""
import math
import os
import sys

import numpy as np

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RAIZ)
from riesgogis.core.fuego import direccion_avance, excentricidad, propagar  # noqa: E402

N, RES, COEF = 201, 30.0, 0.004
CASOS = [("Sin viento", 0, 180), ("Viento 20 km/h del sur", 20, 180), ("Viento 40 km/h del suroeste", 40, 225)]
SALIDA = os.path.join(RAIZ, "docs", "validacion")


def caso(v, desde):
    c0 = N // 2
    clima = [dict(hr=30, temp=28, v=v, dir_desde=desde)] * 30
    t, ros = propagar(np.full((N, N), COEF), np.zeros((N, N)), RES, [(c0, c0)], clima, 1e9)
    e = float(excentricidad(v)[0])
    h = math.radians((desde + 180) % 360)
    yy, xx = np.mgrid[0:N, 0:N]
    ex, no = (xx - c0) * RES, -(yy - c0) * RES
    r = np.hypot(ex, no)
    with np.errstate(invalid="ignore", divide="ignore"):
        gx, gy = ex / r - e * math.sin(h), no / r - e * math.cos(h)
    este, norte, rap = direccion_avance(t, RES, ros)
    m = np.isfinite(este) & (r >= 5 * RES)
    m[:2] = m[-2:] = False
    m[:, :2] = m[:, -2:] = False
    d = np.degrees(np.arctan2(este, norte) - np.arctan2(gx, gy))
    err = np.abs((d + 180) % 360 - 180)
    with np.errstate(invalid="ignore", divide="ignore"):
        K = np.nanmax(np.where(m & (t > 0), r / np.where(t > 0, t, 1), 0))
        vn = K * (1 - e) / np.hypot(gx, gy)
        rel = np.abs(rap / vn - 1) * 100
    est = dict(celdas=int(m.sum()), e=e, cabeza=K,
               ang_mediana=float(np.median(err[m])), ang_p95=float(np.percentile(err[m], 95)),
               ang_max=float(err[m].max()), vel_mediana=float(np.median(rel[m])),
               vel_p95=float(np.percentile(rel[m], 95)))
    return dict(t=t, este=este, norte=norte, gx=gx, gy=gy, err=err, m=m, est=est)


def figura(res, ruta):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ejes = plt.subplots(2, 3, figsize=(15, 9.6), gridspec_kw=dict(height_ratios=[1.35, 1]))
    km = (np.arange(N) - N // 2) * RES / 1000
    paso = 10
    for k, ((titulo, _, _), r) in enumerate(zip(CASOS, res)):
        ax = ejes[0, k]
        t = np.where(np.isfinite(r["t"]), r["t"], np.nan)
        cs = ax.contour(km, -km, t, levels=8, colors="#9ca3af", linewidths=0.7)
        ax.clabel(cs, fmt="%d min", fontsize=6)
        s = slice(paso // 2, None, paso)
        X, Y = np.meshgrid(km[s], -km[s])
        u, w = r["este"][s, s], r["norte"][s, s]
        n = np.hypot(u, w)
        gx, gy = r["gx"][s, s], r["gy"][s, s]
        g = np.hypot(gx, gy)
        ok = r["m"][s, s]
        ax.quiver(X[ok], Y[ok], (gx / g)[ok], (gy / g)[ok], color="#16a34a", scale=28, width=0.006,
                  label="Exacta")
        ax.quiver(X[ok], Y[ok], (u / n)[ok], (w / n)[ok], color="#7f1d1d", scale=28, width=0.003,
                  label="RiesgoGIS")
        ax.set_title(titulo, fontsize=11)
        ax.set_aspect("equal")
        ax.set_xlabel("km (este)")
        if k == 0:
            ax.set_ylabel("km (norte)")
            ax.legend(loc="lower left", fontsize=8)
        ax = ejes[1, k]
        e = r["err"][r["m"]]
        ax.hist(e, bins=np.arange(0, 31, 1), color="#7f1d1d", alpha=0.85)
        st = r["est"]
        ax.axvline(st["ang_mediana"], color="#111827", ls="--", lw=1)
        ax.axvline(st["ang_p95"], color="#111827", ls=":", lw=1)
        ax.set_title(f"Error de dirección: mediana {st['ang_mediana']:.1f}°, p95 {st['ang_p95']:.1f}°",
                     fontsize=10)
        ax.set_xlabel("grados")
        if k == 0:
            ax.set_ylabel("celdas")
    fig.suptitle("Dirección de avance del fuego: RiesgoGIS frente a la solución exacta "
                 "(combustible y terreno homogéneos)", fontsize=12)
    fig.tight_layout()
    fig.savefig(ruta, dpi=110)


def main():
    os.makedirs(SALIDA, exist_ok=True)
    res = [caso(v, d) for _, v, d in CASOS]
    png = os.path.join(SALIDA, "avance_fuego.png")
    figura(res, png)
    L = ["# Validación: dirección de avance del fuego", "",
         "Generado por `scripts/validar_avance_fuego.py` (reproducible, sin internet).", "",
         "**Qué se compara.** Con combustible y terreno homogéneos y viento constante, la hora de llegada del "
         "modelo tiene solución exacta y la dirección de avance del frente es proporcional a r̂ − e·û "
         "(e: excentricidad de la elipse de viento; û: hacia donde sopla). Se compara, celda a celda, la "
         "dirección y la velocidad normal al frente que calcula `riesgogis.core.fuego.direccion_avance` "
         "a partir de la hora de llegada simulada.", "",
         f"Grilla de {N}×{N} celdas de {RES:g} m; se excluyen las celdas a menos de 5 celdas de la ignición.", "",
         "| Caso | Excentricidad | Celdas | Error de dirección (mediana) | p95 | máximo | "
         "Error de velocidad (mediana) | p95 |",
         "|---|---|---|---|---|---|---|---|"]
    for (titulo, _, _), r in zip(CASOS, res):
        s = r["est"]
        L.append(f"| {titulo} | {s['e']:.2f} | {s['celdas']} | {s['ang_mediana']:.1f}° | {s['ang_p95']:.1f}° | "
                 f"{s['ang_max']:.1f}° | {s['vel_mediana']:.1f} % | {s['vel_p95']:.1f} % |")
    L += ["", "![Flechas calculadas y exactas, y distribución del error](avance_fuego.png)", "",
          "**Lectura.** El error de dirección se concentra en pocos grados. Los máximos aparecen en los "
          "flancos de elipses muy alargadas (viento fuerte), donde la propagación por saltos en 32 "
          "direcciones discretas facetea el frente. Ese error viene de la discretización del modelo de "
          "propagación, no del cálculo de la dirección.", "",
          "**Límites.** Esta prueba verifica la coherencia geométrica del cálculo, no la exactitud del modelo "
          "Kitral frente a incendios reales. Para eso están las validaciones contra focos FIRMS del "
          "README.", ""]
    with open(os.path.join(SALIDA, "avance_fuego.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L))
    for (titulo, _, _), r in zip(CASOS, res):
        print(titulo, {k: round(v, 2) for k, v in r["est"].items()})
    print("Escrito:", png)


if __name__ == "__main__":
    main()
