# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Hidrología D8 en numpy puro: relleno de sumideros, dirección de flujo,
acumulación de variables de cuenca, HAND y segmentación de cauces."""
import heapq
import math

import numpy as np

D8 = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]


def _dilatar(m):
    """Dilatación 3x3 de una máscara booleana (sin scipy)."""
    p = np.pad(m, 1, constant_values=False)
    h, w = m.shape
    out = np.zeros_like(m)
    for dr in (-1, 0, 1):
        for dc in (-1, 0, 1):
            out |= p[1 + dr:1 + dr + h, 1 + dc:1 + dc + w]
    return out


def pendiente_grados(dem, res):
    gy, gx = np.gradient(dem, res)
    return np.degrees(np.arctan(np.hypot(gx, gy)))


def sombreado(dem, res, az=315, alt=45):
    base = np.nan_to_num(dem, nan=float(np.nanmin(dem)) if np.isfinite(dem).any() else 0)
    gy, gx = np.gradient(base, res)
    slope = np.arctan(np.hypot(gx, gy))
    aspect = np.arctan2(-gx, gy)
    az, alt = math.radians(az), math.radians(alt)
    return np.clip(np.sin(alt) * np.cos(slope) +
                   np.cos(alt) * np.sin(slope) * np.cos(az - aspect), 0, 1)


def rellenar(dem, sin_dato, cancelado=None):
    """Priority-Flood + epsilon (Barnes et al. 2014). `sin_dato` (mar, vacíos) actúa
    como salida. Devuelve el DEM rellenado (float64, NaN en sin_dato)."""
    h, w = dem.shape
    lleno = np.where(sin_dato, np.nan, np.nan_to_num(dem, nan=0.0)).astype("float64")
    cerrado = sin_dato.copy()
    semilla = np.zeros_like(sin_dato)
    semilla[0, :] = semilla[-1, :] = semilla[:, 0] = semilla[:, -1] = True
    if sin_dato.any():
        semilla |= _dilatar(sin_dato)
    semilla &= ~sin_dato
    pq = [(lleno[r, c], int(r), int(c)) for r, c in zip(*np.nonzero(semilla))]
    heapq.heapify(pq)
    cerrado[semilla] = True
    eps = 1e-4
    plano = lleno.ravel()
    clo = cerrado.ravel()
    push, pop = heapq.heappush, heapq.heappop
    n = 0
    while pq:
        e, r, c = pop(pq)
        n += 1
        if cancelado and n % 200000 == 0 and cancelado():
            raise InterruptedError("Cancelado por el usuario")
        for dr, dc in D8:
            rr, cc = r + dr, c + dc
            if 0 <= rr < h and 0 <= cc < w:
                k = rr * w + cc
                if clo[k]:
                    continue
                clo[k] = True
                v = plano[k]
                if v <= e:
                    v = e + eps
                    plano[k] = v
                push(pq, (v, rr, cc))
    return lleno


def direccion_d8(lleno, res):
    """Índice plano de la celda aguas abajo (-1 = salida)."""
    h, w = lleno.shape
    mejor = np.zeros((h, w))
    abajo = np.full((h, w), -1, dtype=np.int64)
    pad = np.pad(lleno, 1, constant_values=np.nan)
    rr, cc = np.mgrid[0:h, 0:w]
    for dr, dc in D8:
        vec = pad[1 + dr:1 + dr + h, 1 + dc:1 + dc + w]
        with np.errstate(invalid="ignore"):
            pend = (lleno - vec) / (res * math.hypot(dr, dc))
        mejor_aqui = np.nan_to_num(pend, nan=-1) > mejor
        mejor = np.where(mejor_aqui, pend, mejor)
        abajo = np.where(mejor_aqui, (rr + dr) * w + (cc + dc), abajo)
    abajo[np.isnan(lleno)] = -1
    return abajo.ravel()


def orden_topologico(lleno):
    """Celdas válidas de aguas arriba a aguas abajo (el relleno con epsilon
    garantiza que el flujo siempre va a una celda estrictamente más baja)."""
    plano = lleno.ravel()
    valido = np.isfinite(plano)
    orden = np.argsort(-np.nan_to_num(plano, nan=-1e12), kind="stable")
    return orden[valido[orden]]


def acumular(orden, abajo, sumas=None, maximos=None):
    """Acumula hacia aguas abajo arreglos planos: `sumas` (dict nombre->array)
    se suman, `maximos` se propagan como máximo. Devuelve dict de arrays."""
    sumas = sumas or {}
    maximos = maximos or {}
    s_l = {k: np.asarray(v, dtype="float64").tolist() for k, v in sumas.items()}
    m_l = {k: np.asarray(v, dtype="float64").tolist() for k, v in maximos.items()}
    ab = abajo.tolist()
    s_items = list(s_l.values())
    m_items = list(m_l.values())
    for i in orden.tolist():
        d = ab[i]
        if d < 0:
            continue
        for lst in s_items:
            lst[d] += lst[i]
        for lst in m_items:
            if lst[i] > lst[d]:
                lst[d] = lst[i]
    out = {k: np.array(v) for k, v in s_l.items()}
    out.update({k: np.array(v) for k, v in m_l.items()})
    return out


def hand_y_drenaje(orden, abajo, cauce, dem):
    """HAND (altura sobre el cauce al que drena cada celda) y el índice de ese cauce."""
    n = abajo.size
    dren = [-1] * n
    ab = abajo.tolist()
    st = cauce.tolist()
    for i in orden[::-1].tolist():
        if st[i]:
            dren[i] = i
        else:
            d = ab[i]
            dren[i] = dren[d] if d >= 0 else -1
    dren = np.array(dren, dtype=np.int64)
    z = dem.ravel()
    hand = np.full(n, np.nan)
    ok = dren >= 0
    hand[ok] = z[ok] - z[dren[ok]]
    return hand, dren


def segmentos_cauce(cauce, abajo):
    """Divide la red en tramos (cabecera/confluencia -> confluencia/salida).
    Devuelve lista de (celdas, celda_salida_propia)."""
    n = abajo.size
    n_arriba = np.zeros(n, dtype=np.int64)
    idx = np.nonzero(cauce)[0]
    d = abajo[idx]
    m = d >= 0
    dd = d[m]
    np.add.at(n_arriba, dd[cauce[dd]], 1)
    inicios = [i for i in idx.tolist() if n_arriba[i] != 1]
    segs = []
    for s in inicios:
        camino, cur, propia = [s], s, s
        while True:
            nx = abajo[cur]
            if nx < 0 or not cauce[nx]:
                break
            camino.append(int(nx))
            if n_arriba[nx] != 1:
                break
            propia = int(nx)
            cur = nx
        if len(camino) >= 2:
            segs.append((camino, propia))
    return segs


class RedHidrica:
    """Agrupa el preproceso hidrológico de un DEM para reutilizarlo entre motores."""

    def __init__(self, dem, res, sin_dato=None, cancelado=None):
        self.dem = dem
        self.res = res
        self.sin_dato = np.isnan(dem) if sin_dato is None else sin_dato
        self.lleno = rellenar(dem, self.sin_dato, cancelado)
        self.abajo = direccion_d8(self.lleno, res)
        self.orden = orden_topologico(self.lleno)
        valido = np.isfinite(self.lleno.ravel())
        self.area_celda = res * res
        acc = acumular(self.orden, self.abajo,
                       sumas={"area": np.where(valido, self.area_celda, 0.0)},
                       maximos={"hmax": np.where(valido, np.nan_to_num(dem.ravel(), nan=-1e9), -1e9)})
        self.area_m2 = acc["area"]
        self.hmax = acc["hmax"]

    @property
    def area_km2(self):
        return self.area_m2 / 1e6

    def cauces(self, area_min_km2):
        return (self.area_km2 >= area_min_km2) & ~self.sin_dato.ravel()

    def melton(self):
        with np.errstate(invalid="ignore", divide="ignore"):
            return (self.hmax - self.dem.ravel()) / np.sqrt(self.area_m2)


# ------------------------------------------------------------ cuencas aportantes a puntos

def ajustar_a_cauce(area_m2, forma, idx, radio_celdas, valido=None):
    """Mueve la salida `idx` a la celda de mayor área aportante dentro de un círculo de
    `radio_celdas` (ajuste de punto de desagüe, «pour point snapping»). Así un colegio
    a la orilla de una quebrada toma la cuenca de la quebrada y no la de su ladera."""
    h, w = forma
    r, c = divmod(int(idx), w)
    R = int(max(radio_celdas, 0))
    if R == 0:
        return int(idx)
    r0, r1, c0, c1 = max(r - R, 0), min(r + R + 1, h), max(c - R, 0), min(c + R + 1, w)
    yy, xx = np.mgrid[r0:r1, c0:c1]
    disco = (yy - r) ** 2 + (xx - c) ** 2 <= R * R
    sub = area_m2.reshape(h, w)[r0:r1, c0:c1].astype("float64")
    if valido is not None:
        disco &= valido.reshape(h, w)[r0:r1, c0:c1]
    sub = np.where(disco, np.nan_to_num(sub, nan=-1.0), -1.0)
    k = int(np.argmax(sub))
    if sub.flat[k] < 0:
        return int(idx)
    rr, cc = divmod(k, c1 - c0)
    return (r0 + rr) * w + (c0 + cc)


class AguasArriba:
    """Índice inverso de la red D8 (de cada celda a las que le entregan agua), para
    recorrer la cuenca aportante de cualquier celda sin volver a acumular toda la grilla."""

    def __init__(self, abajo):
        abajo = np.asarray(abajo)
        n = abajo.size
        src = np.nonzero(abajo >= 0)[0]
        dst = abajo[src]
        orden = np.argsort(dst, kind="stable")
        self.hijos = src[orden]
        self.n_hijos = np.bincount(dst, minlength=n)
        self.ptr = np.concatenate([[0], np.cumsum(self.n_hijos)])

    def cuenca(self, salida):
        """Índices planos de todas las celdas que drenan a `salida` (incluida)."""
        partes = [np.array([salida], dtype=np.int64)]
        frente = partes[0]
        while frente.size:
            cant = self.n_hijos[frente]
            tot = int(cant.sum())
            if tot == 0:
                break
            ini = np.repeat(self.ptr[frente], cant)
            desfase = np.arange(tot) - np.repeat(np.cumsum(cant) - cant, cant)
            frente = self.hijos[ini + desfase]
            partes.append(frente)
        return np.concatenate(partes)
