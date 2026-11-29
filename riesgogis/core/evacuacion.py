# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Evacuación peatonal a escala de barrio (mesoscópica), independiente de QGIS.

Red caminable de OSM (calles, veredas, escaleras) con velocidad según pendiente
(función de Tobler; escaleras 0,5 subiendo / 0,6 bajando, como el Laboratorio
Peatonal) y congestión por tramo según el diagrama fundamental de Weidmann (1993).
Cada persona sale tras una demora (sismo + reacción con distribución de Rayleigh),
sigue la ruta de menor tiempo a la zona segura y es "alcanzada" si el agua llega a
su posición antes que ella a la zona segura.

Escala: miles a decenas de miles de personas en un barrio. Para la interacción fina
en un punto crítico (pie de escalera, esquina) se exportan los flujos por minuto al
Laboratorio Peatonal."""
import heapq
import math

import numpy as np

CAMINABLE = {"footway", "path", "pedestrian", "steps", "living_street", "residential", "service",
             "tertiary", "tertiary_link", "secondary", "secondary_link", "primary", "primary_link",
             "trunk", "trunk_link", "unclassified", "corridor", "track", "road", "cycleway"}
# ancho útil en evacuación (m): en emergencia se usa también la calzada
ANCHO = {"footway": 2.0, "path": 1.5, "corridor": 2.0, "cycleway": 2.5, "track": 3.0,
         "steps": 1.8, "pedestrian": 6.0, "living_street": 5.0, "service": 4.0,
         "residential": 7.0, "unclassified": 6.0, "road": 6.0, "tertiary": 9.0,
         "tertiary_link": 6.0, "secondary": 10.0, "secondary_link": 7.0, "primary": 12.0,
         "primary_link": 7.0, "trunk": 14.0, "trunk_link": 7.0}
RHO_MAX = 5.4          # personas/m² (Weidmann)
V_REF = 1.34           # m/s, velocidad libre de referencia para elegir rutas


def tobler(pendiente):
    """Factor de velocidad respecto a terreno plano (Tobler 1993), 1 en plano."""
    return np.clip(np.exp(-3.5 * np.abs(pendiente + 0.05)) / math.exp(-3.5 * 0.05), 0.2, 1.1)


def weidmann(densidad):
    """Factor de velocidad por densidad (0..1)."""
    with np.errstate(divide="ignore", invalid="ignore"):
        f = 1.0 - np.exp(-1.913 * (1.0 / np.maximum(densidad, 1e-6) - 1.0 / RHO_MAX))
    return np.clip(f, 0.05, 1.0)


def ancho_osm(tags):
    try:
        w = float(str(tags.get("width", "")).replace(",", ".").split()[0])
        if 0.5 <= w <= 40:
            return w
    except (ValueError, IndexError):
        pass
    return ANCHO.get(tags.get("highway"), 4.0)


class Red:
    """Grafo dirigido (cada tramo en ambos sentidos) en coordenadas métricas."""

    def __init__(self, lineas, elevacion, tipos=None):
        """lineas: iterable de (xy Nx2 en metros, tipo, ancho_m o None, nombre);
        elevacion(x, y) -> z (m). Los tramos se conectan donde comparten vértice."""
        ids, xs, ys = {}, [], []
        tramos = []
        for k, (xy, tipo, ancho, nombre) in enumerate(lineas):
            if tipo and tipo not in (tipos or CAMINABLE):
                continue
            idx = []
            for x, y in xy:
                c = (round(float(x), 2), round(float(y), 2))
                if c not in ids:
                    ids[c] = len(xs)
                    xs.append(c[0])
                    ys.append(c[1])
                idx.append(ids[c])
            w = ancho if ancho else ANCHO.get(tipo, 4.0)
            for a, b in zip(idx[:-1], idx[1:]):
                if a != b:
                    tramos.append((a, b, tipo or "residential", w, nombre or "", k))
        if not tramos:
            raise ValueError("La red de OSM no tiene calles ni veredas en el área")
        self.x, self.y = np.array(xs), np.array(ys)
        self.z = elevacion(self.x, self.y)
        a = np.array([t[0] for t in tramos])
        b = np.array([t[1] for t in tramos])
        # dirigido: e y e+n son el mismo tramo en sentidos opuestos
        self.n_tramos = len(tramos)
        self.u = np.concatenate([a, b])
        self.v = np.concatenate([b, a])
        self.tipo = np.array([t[2] for t in tramos] * 2)
        self.ancho = np.array([t[3] for t in tramos] * 2, dtype=float)
        self.nombre = [t[4] for t in tramos]
        self.via_id = np.array([t[5] for t in tramos], dtype=np.int64)
        self.largo = np.hypot(self.x[self.v] - self.x[self.u], self.y[self.v] - self.y[self.u])
        self.largo = np.maximum(self.largo, 0.5)
        dz = self.z[self.v] - self.z[self.u]
        dz = np.where(np.isfinite(dz), dz, 0.0)
        pend = np.clip(dz / self.largo, -1.0, 1.0)
        escal = self.tipo == "steps"
        self.factor = np.where(escal, np.where(dz > 0, 0.5, 0.6), tobler(pend))
        # densidad por bloques de >= 15 m de una misma vía (un tramo de 1 m con una persona
        # no es "congestión"); ambos sentidos comparten bloque
        via = np.array([t[5] for t in tramos])
        bloque = np.zeros(self.n_tramos, dtype=np.int64)
        nb, acum, prev = -1, 0.0, None
        for e in range(self.n_tramos):
            if via[e] != prev or acum >= 15.0:
                nb += 1
                acum = 0.0
                prev = via[e]
            bloque[e] = nb
            acum += self.largo[e]
        self.bloque = np.concatenate([bloque, bloque])
        area_b = np.bincount(bloque, weights=self.largo[:self.n_tramos] * self.ancho[:self.n_tramos])
        self.area = area_b[self.bloque]
        self._componente_principal()

    @property
    def n_nodos(self):
        return len(self.x)

    def _componente_principal(self):
        padre = np.arange(self.n_nodos)

        def raiz(i):
            while padre[i] != i:
                padre[i] = padre[padre[i]]
                i = padre[i]
            return i
        for a, b in zip(self.u[:self.n_tramos], self.v[:self.n_tramos]):
            ra, rb = raiz(a), raiz(b)
            if ra != rb:
                padre[ra] = rb
        r = np.array([raiz(i) for i in range(self.n_nodos)])
        val, cnt = np.unique(r, return_counts=True)
        self.principal = r == val[np.argmax(cnt)]

    def mas_cercano(self, x, y, solo_principal=True):
        """Índice del nodo más cercano a cada punto (por bloques, sin scipy)."""
        idx = np.nonzero(self.principal)[0] if solo_principal else np.arange(self.n_nodos)
        nx, ny = self.x[idx], self.y[idx]
        out = np.empty(len(x), dtype=np.int64)
        dist = np.empty(len(x))
        for i in range(0, len(x), 512):
            dx = x[i:i + 512, None] - nx[None, :]
            dy = y[i:i + 512, None] - ny[None, :]
            d2 = dx * dx + dy * dy
            k = np.argmin(d2, axis=1)
            out[i:i + 512] = idx[k]
            dist[i:i + 512] = np.sqrt(d2[np.arange(len(k)), k])
        return out, dist

    def rutas_a_seguro(self, seguros, costo=None):
        """Dijkstra multiorigen desde los nodos seguros sobre el grafo invertido.
        Devuelve (tiempo_s, tramo_siguiente) por nodo; -1 = seguro o sin ruta."""
        if costo is None:
            costo = self.largo / (V_REF * self.factor)
        if not hasattr(self, "_entrantes"):
            self._entrantes = [[] for _ in range(self.n_nodos)]     # tramos e con v[e] == nodo
            for e in range(len(self.u)):
                self._entrantes[self.v[e]].append(e)
        entrantes = self._entrantes
        t = np.full(self.n_nodos, np.inf)
        sig = np.full(self.n_nodos, -1, dtype=np.int64)
        h = []
        for s in np.nonzero(seguros)[0]:
            t[s] = 0.0
            h.append((0.0, int(s)))
        heapq.heapify(h)
        while h:
            d, n = heapq.heappop(h)
            if d > t[n]:
                continue
            for e in entrantes[n]:
                m = self.u[e]
                nd = d + costo[e]
                if nd < t[m]:
                    t[m] = nd
                    sig[m] = e
                    heapq.heappush(h, (nd, int(m)))
        return t, sig


def _admitir(bloques, ocup, cap, rng):
    """Cuántos de los que quieren entrar a cada bloque caben (orden aleatorio)."""
    if not len(bloques):
        return np.zeros(0, bool)
    orden = rng.permutation(len(bloques))
    b = bloques[orden]
    o = np.argsort(b, kind="stable")
    bs = b[o]
    inicio_grupo = np.r_[0, np.nonzero(np.diff(bs))[0] + 1]
    rango = np.arange(len(bs)) - np.repeat(inicio_grupo, np.diff(np.r_[inicio_grupo, len(bs)]))
    ok_s = rango < (cap[bs] - ocup[bs])
    ok = np.zeros(len(bloques), bool)
    ok[orden[o]] = ok_s
    return ok


def simular(red, origen, salida_s, vdes, seguros, sig, t_agua_xy, duracion_s=1800, dt=2.0,
            paso_foto_s=30, reruteo_s=60, rho_atasco=4.0, semilla=0, cancelado=None, progreso=None):
    """Cada persona sigue, nodo a nodo, el tramo de menor tiempo hacia la zona segura.
    Cada `reruteo_s` las rutas se recalculan con la congestión del último intervalo (la gente
    evita la escalera atochada si hay otra). Un bloque con `rho_atasco` personas/m² no admite
    más: se forma cola en la entrada. t_agua_xy(x, y) -> segundos en que el agua llega al punto."""
    rng = np.random.default_rng(semilla)
    n = len(origen)
    E = len(red.u)
    NB = int(red.bloque.max()) + 1
    cap = np.floor(rho_atasco * np.bincount(red.bloque, weights=red.area / 2, minlength=NB)
                   / np.maximum(np.bincount(red.bloque, minlength=NB) / 2, 1)).astype(int)
    cap = np.maximum(cap, 2)
    costo_libre = red.largo / (V_REF * red.factor)
    cur = np.full(n, -1, dtype=np.int64)            # tramo actual
    s = np.zeros(n)
    estado = np.zeros(n, dtype=np.int8)             # 0 en casa, 1 caminando, 2 a salvo, 3 alcanzado
    llegada = np.full(n, np.nan)
    ya = seguros[origen]
    estado[ya] = 2
    llegada[ya] = 0.0
    sin_ruta = (sig[origen] < 0) & ~ya
    paso_por = np.zeros(E)
    dens_max = np.zeros(E)
    fotos, dens_min, entradas_min = [], [], []
    px, py = red.x[origen].astype(float), red.y[origen].astype(float)
    acum_dens = np.zeros(E)
    entradas = np.zeros(E)
    tr_a, tr_t, tr_e = [], [], []                   # cada vez que alguien entra a un tramo
    pasos_int = 0
    t = 0.0
    prox_foto = 0.0
    prox_ruta = reruteo_s
    while t <= duracion_s + 1e-9:
        if t >= prox_foto - 1e-9:
            fotos.append((t, px.copy(), py.copy(), estado.copy()))
            prox_foto += paso_foto_s
        mov = np.nonzero(estado == 1)[0]
        ocup = np.bincount(red.bloque[cur[mov]], minlength=NB) if len(mov) else np.zeros(NB, int)
        # salen de casa si su primer tramo tiene espacio
        cand = np.nonzero((estado == 0) & (salida_s <= t) & ~sin_ruta)[0]
        if len(cand):
            e0 = sig[origen[cand]]
            ok = (e0 >= 0) & _admitir(red.bloque[np.maximum(e0, 0)], ocup, cap, rng)
            k = cand[ok]
            cur[k] = e0[ok]
            s[k] = 0.0
            estado[k] = 1
            np.add.at(ocup, red.bloque[cur[k]], 1)
            np.add.at(entradas, cur[k], 1)
            tr_a.append(k); tr_t.append(np.full(len(k), t)); tr_e.append(cur[k].copy())
        mov = np.nonzero(estado == 1)[0]
        if len(mov):
            dens = ocup[red.bloque] / red.area
            dens_max = np.maximum(dens_max, dens)
            acum_dens += dens
            e = cur[mov]
            v = vdes[mov] * red.factor[e] * weidmann(dens[e])
            s[mov] += v * dt
            for _ in range(30):                      # tramos completados en este paso
                fin = mov[s[mov] >= red.largo[cur[mov]]]
                if not len(fin):
                    break
                nodo = red.v[cur[fin]]
                llega = seguros[nodo]
                k = fin[llega]
                if len(k):
                    np.add.at(paso_por, cur[k], 1)
                    np.add.at(ocup, red.bloque[cur[k]], -1)
                    estado[k] = 2
                    llegada[k] = t + dt
                sigue = fin[~llega]
                nxt = sig[red.v[cur[sigue]]]
                atascado = nxt < 0
                b_old = red.bloque[cur[sigue]]
                b_new = red.bloque[np.maximum(nxt, 0)]
                mismo = (b_old == b_new) & ~atascado
                quiere = ~mismo & ~atascado
                ok = mismo.copy()
                ok[quiere] = _admitir(b_new[quiere], ocup, cap, rng)
                pasa = sigue[ok]
                np.add.at(paso_por, cur[pasa], 1)
                np.add.at(ocup, b_old[ok], -1)
                np.add.at(ocup, b_new[ok], 1)
                s[pasa] -= red.largo[cur[pasa]]
                cur[pasa] = nxt[ok]
                np.add.at(entradas, cur[pasa], 1)
                tr_a.append(pasa); tr_t.append(np.full(len(pasa), t + dt)); tr_e.append(cur[pasa].copy())
                espera = sigue[~ok]
                s[espera] = red.largo[cur[espera]]       # cola al final del tramo
                mov = pasa
        # posiciones
        cam = np.nonzero(estado == 1)[0]
        if len(cam):
            e = cur[cam]
            f = np.clip(s[cam] / red.largo[e], 0, 1)
            px[cam] = red.x[red.u[e]] + f * (red.x[red.v[e]] - red.x[red.u[e]])
            py[cam] = red.y[red.u[e]] + f * (red.y[red.v[e]] - red.y[red.u[e]])
        lleg = np.nonzero((estado == 2) & (cur >= 0))[0]
        if len(lleg):
            px[lleg] = red.x[red.v[cur[lleg]]]
            py[lleg] = red.y[red.v[cur[lleg]]]
        # el agua alcanza a quienes no están a salvo
        pend = np.nonzero((estado == 0) | (estado == 1))[0]
        if len(pend):
            alc = pend[t_agua_xy(px[pend], py[pend]) <= t]
            estado[alc] = 3
        pasos_int += 1
        t += dt
        if t >= prox_ruta - 1e-9:
            d_media = acum_dens / max(pasos_int, 1)
            dens_min.append((t, d_media))
            entradas_min.append((t, entradas))
            if reruteo_s:
                costo = red.largo / (V_REF * red.factor * weidmann(d_media)) + 0.0
                _, sig = red.rutas_a_seguro(seguros, costo)
            acum_dens = np.zeros(E)
            entradas = np.zeros(E)
            pasos_int = 0
            prox_ruta += reruteo_s
            if progreso:
                progreso(t / duracion_s)
        if cancelado and cancelado():
            raise InterruptedError("Cancelado por el usuario")
        if not ((estado == 0) | (estado == 1)).any():
            fotos.append((t, px.copy(), py.copy(), estado.copy()))
            break
    return dict(fotos=fotos, llegada=llegada, estado=estado, paso_por=paso_por, dens_max=dens_max,
                dens_min=dens_min, entradas_min=entradas_min, sin_ruta=sin_ruta,
                transiciones=(np.concatenate(tr_a) if tr_a else np.zeros(0, int),
                              np.concatenate(tr_t) if tr_t else np.zeros(0),
                              np.concatenate(tr_e) if tr_e else np.zeros(0, int)))
