# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Propagación de incendios con el sistema de combustibles Kitral (Chile), sin
dependencias externas.

Velocidad de propagación de superficie de cada modelo de combustible Kitral según la
formulación implementada por Fire2a en Cell2Fire-W (Carrasco-Barra et al.,
FuelModelKitral.cpp, GPL-3.0); aquí se reescribe en Python a partir de sus ecuaciones,
sin copiar código:

    contenido de humedad del combustible fino (%)
        ch  = 4 + 16 / (1 + exp(-0,081·(HR − 57,09))) − 0,00982·T
    factor de humedad   fch = min(51,43; 52,3342 · ch^−1,3035)
    factor de viento    fv  = −12,86 · exp(−0,04316 · V) + 13,8          (V en km/h)
    factor de pendiente fp  = 1 + 0,023322·p + 0,00013585·p²             (p en %, sentido del avance)
    velocidad frontal   R   = coef_Kitral · 60 · fch · (fv + fp)          (m/min)

La forma elíptica (relación largo/ancho) depende del viento:
    LB = 1 + (2,233·e^(0,01031·V) − 2,233)²,   e = √(1 − 1/LB²)
    R(θ) = R · (1 − e) / (1 − e·cos θ)       θ = ángulo entre el avance y la dirección del viento

El tiempo de llegada del fuego a cada celda se calcula con el camino de tiempo mínimo
(Dijkstra) sobre 32 direcciones (saltos de hasta 3 celdas), con meteorología horaria: la velocidad de cada paso usa la
hora en que el fuego llega a la celda. No modela pavesas (focos secundarios), fuego de
copa ni combate."""
import heapq
import math
import unicodedata

import numpy as np

# código, nombre, coeficiente de propagación (Fire2a / Kitral) y color (tabla de Fire2a)
KITRAL = {
    1: ("PCH1", "Pastizales mesomórficos densos", 0.018880, (209, 255, 115)),
    2: ("PCH2", "Pastizales mesomórficos ralos", 0.016027, (34, 102, 51)),
    3: ("PCH3", "Pastizales higromórficos densos", 0.010235, (131, 199, 149)),
    4: ("PCH4", "Pastizales higromórficos ralos", 0.008690, (112, 168, 0)),
    5: ("PCH5", "Chacarería, viñedos y frutales", 0.001009, (223, 184, 230)),
    6: ("MT01", "Matorrales mesomórficos densos", 0.007603, (172, 102, 237)),
    7: ("MT02", "Matorrales mesomórficos medios y ralos", 0.008147, (112, 12, 242)),
    8: ("MT03", "Matorrales higromórficos densos", 0.001672, (196, 189, 151)),
    9: ("MT04", "Matorrales higromórficos medios y ralos", 0.004886, (137, 112, 68)),
    10: ("MT05", "Formaciones con predominancia de Chusquea", 0.010321, (196, 189, 151)),
    11: ("MT06", "Formaciones con predominancia de Ulex", 0.009234, (251, 190, 185)),
    12: ("MT07", "Renovales nativos (no siempreverde)", 0.001787, (247, 104, 161)),
    13: ("MT08", "Renovales nativos siempreverdes", 0.004342, (174, 1, 126)),
    14: ("BN01", "Alerzales", 0.002249, (255, 255, 190)),
    15: ("BN02", "Araucaria", 0.001441, (230, 230, 0)),
    16: ("BN03", "Arbolado nativo denso", 0.000979, (255, 211, 127)),
    17: ("BN04", "Arbolado nativo de densidad media", 0.001556, (255, 170, 0)),
    18: ("BN05", "Arbolado nativo de densidad baja", 0.002365, (230, 152, 0)),
    19: ("PL01", "Plantación conífera nueva (0-3 años)", 0.013174, (120, 20, 20)),
    20: ("PL02", "Plantación conífera joven (4-11) sin manejo", 0.005973, (110, 10, 10)),
    21: ("PL03", "Plantación conífera adulta (12-17) sin manejo", 0.002481, (99, 0, 0)),
    22: ("PL04", "Plantación conífera mayor (>17) sin manejo", 0.002712, (90, 0, 0)),
    23: ("PL05", "Plantación conífera joven con manejo", 0.006516, (130, 40, 40)),
    24: ("PL06", "Plantación conífera adulta con manejo", 0.003255, (140, 50, 50)),
    25: ("PL07", "Plantación conífera mayor con manejo", 0.002596, (150, 60, 60)),
    26: ("PL08", "Plantación de eucalipto nueva (0-3)", 0.009777, (180, 90, 40)),
    27: ("PL09", "Plantación de eucalipto joven (4-10)", 0.005429, (160, 70, 30)),
    28: ("PL10", "Plantación de eucalipto adulta (>10)", 0.003799, (140, 60, 20)),
    29: ("PL11", "Plantación latifoliada y mixta", 0.001325, (120, 80, 50)),
    30: ("DX01", "Desechos de tala rasa de plantaciones", 0.002134, (255, 211, 127)),
    31: ("DX02", "Desechos de tala rasa de bosque nativo", 0.001903, (255, 211, 127)),
}
NO_COMBUSTIBLE = 101
AGUA = 102
NOMBRE_NC = {NO_COMBUSTIBLE: "No combustible (urbano, suelo desnudo)", AGUA: "Agua"}
URBANO = 103          # urbano: no combustible salvo que se pida propagación urbana
COD = {v[0]: k for k, v in KITRAL.items()}


def _n(t):
    return unicodedata.normalize("NFKD", str(t or "")).encode("ascii", "ignore").decode().lower()


def kitral_de_conaf(uso, subuso, estructura="", cobertura="", tipo="", especie=""):
    """Modelo Kitral (código 1-31, 101 no combustible, 102 agua, 103 urbano) para un polígono
    del Catastro de uso de la tierra de CONAF. Correspondencia propia de RiesgoGIS (ajustable):
    se apoya en la descripción de cada modelo Kitral."""
    u, s, e, c, t, sp = map(_n, (uso, subuso, estructura, cobertura, tipo, especie))
    denso = any(k in c for k in ("denso", "semidenso")) and "muy" not in c
    if "agua" in u or "lago" in s or "rio" in s or "embalse" in s:
        return AGUA
    if "urban" in u or "ciudad" in s or "industrial" in s:
        return URBANO
    if "minera" in s or "desprovist" in u or "sin vegetacion" in s or "nieve" in u or "glaciar" in u \
            or "playa" in s or "duna" in s or "roca" in s:
        return NO_COMBUSTIBLE
    if "plantacion" in s:
        euca = "eucal" in sp or "eucal" in t
        pino = "pinus" in sp or "pino" in sp or "conifer" in t or "pino" in t
        if "cosech" in e or "recien" in e or "nueva" in e:
            return COD["PL08"] if euca else COD["PL01"]
        joven = "joven" in e
        if euca:
            return COD["PL09"] if joven else COD["PL10"]
        if pino:
            return COD["PL02"] if joven else COD["PL04"]
        return COD["PL11"]
    if "mixto" in s:
        return COD["PL11"]
    if "nativo" in s:
        if "alerce" in t:
            return COD["BN01"]
        if "araucaria" in t:
            return COD["BN02"]
        if "renoval" in e and "adulto" not in e:
            return COD["MT08"] if "siempreverde" in t else COD["MT07"]
        if "denso" in c and "semi" not in c:
            return COD["BN03"]
        if "semidenso" in c:
            return COD["BN04"]
        return COD["BN05"]
    if "matorral" in s:
        if "suculenta" in s or "pradera" in s:
            return COD["MT02"]
        return COD["MT01"] if denso else COD["MT02"]
    if "humedal" in u or "vega" in s or "marisma" in s or "bofedal" in s:
        return COD["PCH3"]
    if "estepa" in s:
        return COD["PCH2"]
    if "pradera" in s and "cultivo" in s:
        return COD["PCH2"]
    if "pradera" in s or "pradera" in u:
        return COD["PCH1"]
    if "agricola" in u or "agricola" in s or "cultivo" in s:
        return COD["PCH5"]
    return None


# -------------------------------------------------------------- factores Kitral
def humedad_fino(hr, temp):
    return 4.0 + 16.0 / (1.0 + np.exp(-0.081 * (np.asarray(hr, float) - 57.09))) - 0.00982 * np.asarray(temp, float)


def factor_humedad(hr, temp):
    ch = np.maximum(humedad_fino(hr, temp), 0.5)
    return np.minimum(51.43, 52.3342 * ch ** -1.3035)


def factor_viento(v_kmh):
    return -12.86 * np.exp(-0.04316 * np.asarray(v_kmh, float)) + 13.8


def factor_pendiente(p_pct):
    p = np.asarray(p_pct, float)
    return np.clip(1.0 + 0.023322 * p + 0.00013585 * p * p, 0.1, None)


def excentricidad(v_kmh):
    lb = 1.0 + (2.233 * np.exp(0.01031 * np.asarray(v_kmh, float)) - 2.233) ** 2
    return np.sqrt(np.clip(1.0 - 1.0 / lb ** 2, 0.0, 0.999)), lb


def velocidad_frontal(coef, hr, temp, v_kmh, p_pct=0.0):
    """Velocidad del frente en m/min (dirección del viento)."""
    return coef * 60.0 * factor_humedad(hr, temp) * (factor_viento(v_kmh) + factor_pendiente(p_pct))


class VientoRelieve:
    """Ajuste del viento al relieve según MicroMet (Liston y Elder, 2006, J. Hydrometeorology 7:217):
    el viento regional se acelera en laderas de barlovento y lomas (curvatura convexa) y se frena a
    sotavento y en fondos de quebrada; además se desvía hasta ~30° siguiendo la pendiente.

        Ωs = β·cos(ξ − θ)  (pendiente en la dirección del viento; β pendiente, θ orientación,
                            ξ dirección desde donde sopla), escalada a ±0,5
        Ωc = curvatura a la escala η, escalada a ±0,5
        W  = V · (1 + γs·Ωs + γc·Ωc)            γs = γc = 0,5
        ξ' = ξ − 0,5·Ωs·sin(2(θ − ξ))

    No resuelve canalización por conservación de masa ni brisas térmicas (eso es WindNinja):
    es un ajuste rápido, sin dependencias, que corrige el sesgo más grueso del viento promedio."""

    def __init__(self, dem, res, escala_m=300.0, gs=0.5, gc=0.5):
        z = np.asarray(dem, float)
        valido = np.isfinite(z)
        zf = np.where(valido, z, np.nanmean(z) if valido.any() else 0.0)
        gy, gx = np.gradient(zf, res)                  # gy: hacia abajo en filas (sur)
        dzdx, dzdy = gx, -gy                           # este, norte
        self.beta = np.arctan(np.hypot(dzdx, dzdy))
        self.orient = np.arctan2(-dzdx, -dzdy)         # azimut hacia donde mira la ladera (cuesta abajo)
        b99 = float(np.nanpercentile(self.beta, 99)) if valido.any() else 0.0
        self.b_esc = max(b99, 1e-6)
        k = max(1, int(round(escala_m / res)))
        pad = np.pad(zf, k, mode="edge")
        H, W = zf.shape

        def d(dr, dc):
            return pad[k + dr:k + dr + H, k + dc:k + dc + W]
        e = 2.0 * k * res
        e2 = 2.0 * math.sqrt(2.0) * k * res
        curv = 0.25 * ((zf - (d(0, -k) + d(0, k)) / 2) / e + (zf - (d(-k, 0) + d(k, 0)) / 2) / e
                       + (zf - (d(k, -k) + d(-k, k)) / 2) / e2 + (zf - (d(-k, -k) + d(k, k)) / 2) / e2)
        c99 = float(np.nanpercentile(np.abs(curv), 99)) if valido.any() else 0.0
        self.omega_c = np.clip(curv / (2.0 * max(c99, 1e-9)), -0.5, 0.5)
        self.gs, self.gc = gs, gc
        self.escala_m = escala_m

    def campo(self, v_kmh, dir_desde):
        """(velocidad km/h, dirección desde) por celda para el viento regional dado."""
        xi = math.radians(dir_desde)
        om_s = np.clip(self.beta * np.cos(xi - self.orient) / (2.0 * self.b_esc), -0.5, 0.5)
        w = np.clip(1.0 + self.gs * om_s + self.gc * self.omega_c, 0.2, 2.0)
        desvio = -0.5 * om_s * np.sin(2.0 * (self.orient - xi))
        return v_kmh * w, (np.degrees(xi + desvio)) % 360.0


def vecinos(radio=3):
    """Saltos de la grilla con dirección única (mcd = 1) hasta `radio` celdas: 8 (radio 1),
    16 (2), 32 (3) o 48 (4) direcciones. Con viento fuerte la elipse de fuego es muy
    alargada y hace falta resolución angular fina para no frenar artificialmente la cabeza."""
    out = []
    for dr in range(-radio, radio + 1):
        for dc in range(-radio, radio + 1):
            if (dr or dc) and math.gcd(abs(dr), abs(dc)) == 1:
                out.append((dr, dc))
    return out


VECINOS = vecinos(2)


def propagar(coef, dem, res, ignicion, clima, duracion_min, desfase_min=0.0, radio=3, cancelado=None,
             progreso=None, relieve=None):
    """Tiempo de llegada del fuego (min desde la ignición) por celda.

    coef: coeficiente Kitral por celda (0 o NaN = no arde); dem: elevación (m);
    ignicion: lista de (fila, col); clima: lista horaria de dict(hr, temp, v, dir_desde)
    empezando en la hora de la ignición (dir_desde en grados meteorológicos: de dónde viene);
    desfase_min: minutos entre el comienzo de esa hora y la ignición.
    relieve: VientoRelieve opcional; si se da, el viento de cada hora se ajusta celda a celda.
    Devuelve (llegada, velocidad del paso que la alcanzó)."""
    alto, ancho = coef.shape
    n = alto * ancho
    c = np.nan_to_num(coef, nan=0.0).ravel().astype(np.float64)
    z = np.nan_to_num(dem, nan=0.0).ravel().astype(np.float64)
    t = np.full(n, np.inf)
    ros = np.zeros(n)
    hechos = np.zeros(n, dtype=bool)
    H = len(clima)
    # por hora: factor común (fch) y, por dirección, viento elíptico y fv
    fch = np.array([float(factor_humedad(k["hr"], k["temp"])) for k in clima])
    fv = np.array([float(factor_viento(k["v"])) for k in clima])
    ecc = np.array([float(excentricidad(k["v"])[0]) for k in clima])
    hacia = np.radians([(k["dir_desde"] + 180.0) % 360.0 for k in clima])   # rumbo hacia donde sopla
    vec = []
    for dr, dc in vecinos(radio):
        d = res * math.hypot(dr, dc)
        rumbo = math.atan2(dc, -dr)            # 0 = norte, sentido horario (filas crecen al sur)
        ell = (1 - ecc) / (1 - ecc * np.cos(rumbo - hacia))     # por hora
        # celdas intermedias que el salto atraviesa (deben ser combustibles)
        n_int = max(abs(dr), abs(dc))
        inter = [(int(round(dr * k / n_int)), int(round(dc * k / n_int))) for k in range(1, n_int)]
        vec.append((dr, dc, d, ell, inter, rumbo))
    h_ini = []
    for r, col in ignicion:
        i = r * ancho + col
        if 0 <= r < alto and 0 <= col < ancho and c[i] > 0:
            t[i] = 0.0
            h_ini.append((0.0, i))
    heapq.heapify(h_ini)
    cola = h_ini
    pasos = 0
    h_campo, fv_c, ecc_c, hacia_c = -1, None, None, None
    while cola:
        ti, i = heapq.heappop(cola)
        if hechos[i]:
            continue
        hechos[i] = True
        if ti > duracion_min:
            break
        hh = min(int((ti + desfase_min) // 60), H - 1)
        r, col = divmod(i, ancho)
        base = c[i] * 60.0 * fch[hh]
        if relieve is not None:
            if hh != h_campo:                  # el tiempo solo avanza: un campo por hora, a demanda
                vv, dd = relieve.campo(clima[hh]["v"], clima[hh]["dir_desde"])
                fv_c = factor_viento(vv).ravel()
                ecc_c = excentricidad(vv)[0].ravel()
                hacia_c = np.radians((dd + 180.0) % 360.0).ravel()
                h_campo = hh
            f_v = fv_c[i]
            e_i, h_i = ecc_c[i], hacia_c[i]
        else:
            f_v = fv[hh]
        zi = z[i]
        for dr, dc, d, ell, inter, rumbo in vec:
            rr, cc = r + dr, col + dc
            if rr < 0 or rr >= alto or cc < 0 or cc >= ancho:
                continue
            j = rr * ancho + cc
            if hechos[j] or c[j] <= 0:
                continue
            bloqueado = False
            for ir, ic in inter:
                if c[(r + ir) * ancho + col + ic] <= 0:
                    bloqueado = True
                    break
            if bloqueado:
                continue
            p = (z[j] - zi) / d * 100.0
            fp = 1.0 + 0.023322 * p + 0.00013585 * p * p
            if fp < 0.1:
                fp = 0.1
            if relieve is not None:
                v = base * (f_v + fp) * (1.0 - e_i) / (1.0 - e_i * math.cos(rumbo - h_i))
            else:
                v = base * (f_v + fp) * ell[hh]
            if v <= 1e-6:
                continue
            tj = ti + d / v
            if tj < t[j]:
                t[j] = tj
                ros[j] = v
                heapq.heappush(cola, (tj, j))
        pasos += 1
        if pasos % 20000 == 0:
            if cancelado and cancelado():
                raise InterruptedError("Cancelado por el usuario")
            if progreso:
                progreso(min(ti / duracion_min, 1.0))
    t[t > duracion_min] = np.inf
    ros[~np.isfinite(t)] = 0
    return t.reshape(alto, ancho), ros.reshape(alto, ancho)


def clima_horario(met, inicio, horas):
    """Serie horaria media del área desde la hora de inicio (naive local). El viento se promedia
    como vector. Devuelve lista de dict(hora, hr, temp, v, dir_desde)."""
    hs = [h.replace(tzinfo=None) for h in met.horas]
    i0 = next((k for k, h in enumerate(hs) if h >= inicio.replace(minute=0, second=0, microsecond=0)), None)
    if i0 is None:
        raise ValueError(f"La meteorología no cubre el inicio {inicio:%Y-%m-%d %H:%M} "
                         f"(disponible {hs[0]:%Y-%m-%d %H:%M} a {hs[-1]:%Y-%m-%d %H:%M})")
    D = met.datos
    out = []
    for k in range(i0, min(i0 + int(math.ceil(horas)) + 1, len(hs))):
        v = D["wind_speed_10m"][:, k]
        di = np.radians(D["wind_direction_10m"][:, k])
        ok = np.isfinite(v) & np.isfinite(di)
        u = np.nanmean(v[ok] * np.sin(di[ok])) if ok.any() else 0.0
        w = np.nanmean(v[ok] * np.cos(di[ok])) if ok.any() else 0.0
        out.append(dict(hora=hs[k], hr=float(np.nanmean(D["relative_humidity_2m"][:, k])),
                        temp=float(np.nanmean(D["temperature_2m"][:, k])),
                        v=float(np.nanmean(v[ok])) if ok.any() else 0.0,
                        v_medio=float(np.nanmean(v[ok])) if ok.any() else 0.0,
                        rafaga=float(np.nanmean(D["wind_gusts_10m"][:, k])) if "wind_gusts_10m" in D else None,
                        dir_desde=float((math.degrees(math.atan2(u, w)) + 360) % 360)))
    return out


def _derivada(t, eje, paso):
    """Derivada centrada de `t` a lo largo de `eje`, con diferencia hacia un lado donde un
    vecino falta (borde del área quemada) y NaN donde faltan los dos."""
    a = np.full_like(t, np.nan)
    b = np.full_like(t, np.nan)
    sl = [slice(None)] * 2
    s0, s1 = list(sl), list(sl)
    s0[eje], s1[eje] = slice(1, None), slice(None, -1)
    a[tuple(s1)] = t[tuple(s0)]            # vecino siguiente
    b[tuple(s0)] = t[tuple(s1)]            # vecino anterior
    centro = (a - b) / (2 * paso)
    adelante = (a - t) / paso
    atras = (t - b) / paso
    return np.where(np.isfinite(centro), centro, np.where(np.isfinite(adelante), adelante, atras))


def direccion_avance(t, res, ros=None):
    """Dirección y rapidez de avance del fuego a partir de la hora de llegada `t` (min).

    El frente avanza en la dirección del gradiente de `t` (de llegadas tempranas a tardías).
    Devuelve (este, norte, rapidez): componentes en m/min con norte positivo hacia arriba,
    listas para una representación de campo vectorial. NaN fuera del área quemada.

    La rapidez es la del frente en dirección normal, 1/|∇t|. Si se entrega `ros` (velocidad
    del paso del modelo, medida a lo largo del rayo desde la ignición, nunca menor que la
    normal) se usa como tope, para evitar valores enormes donde t es casi plano (ignición)."""
    t = np.where(np.isfinite(t), t, np.nan).astype("float64")
    dx = _derivada(t, 1, res)                 # min/m hacia el este (columnas)
    dy = -_derivada(t, 0, res)                # min/m hacia el norte (las filas crecen al sur)
    g = np.hypot(dx, dy)
    with np.errstate(invalid="ignore", divide="ignore"):
        ok = np.isfinite(g) & (g > 0)
        rapidez = np.where(ok, 1.0 / g, np.nan)
        if ros is not None:
            rapidez = np.where(np.isfinite(ros) & (ros > 0), np.minimum(rapidez, ros), rapidez)
        rapidez = np.where(np.isfinite(t), rapidez, np.nan)
        este = np.where(ok, dx / g * rapidez, np.nan)
        norte = np.where(ok, dy / g * rapidez, np.nan)
    return este, norte, rapidez
