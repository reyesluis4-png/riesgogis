# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Motores de cálculo intercambiables. Cada motor declara sus insumos y
parámetros; la interfaz de QGIS y la CLI se generan a partir de esa declaración."""

MOTORES = {}


class Motor:
    id = ""
    titulo = ""
    grupo = "Amenazas"
    descripcion = ""
    insumos = []          # lista de Insumo
    parametros = []       # lista de Parametro
    naturaleza = "modelo"  # modelo | simulacion | observacion | indice | agregacion (trazabilidad.NATURALEZAS)
    referencias = []      # base metodológica citable (obligatoria: regla de oro, docs/PRINCIPIOS.md)
    advertencia = ("Herramienta de screening de susceptibilidad. No reemplaza estudios "
                   "fundados de riesgo ni la cartografía oficial (SHOA, SERNAGEOMIN, SENAPRED, "
                   "DOH, instrumentos de planificación).")

    def parametros_por_defecto(self):
        return {p.nombre: p.defecto for p in self.parametros}

    def ejecutar(self, ctx, salida):
        raise NotImplementedError


def registrar(cls):
    MOTORES[cls.id] = cls()
    return cls


from . import aluvion, inundacion, tsunami, incendio, pronostico, observacion, evacuacion, propagacion, multiamenaza, respuesta, cuencas, oficial  # noqa: E402,F401

# población por manzana (Censo 2024) como insumo opcional de todas las órdenes con zonas de impacto
from ..poblacion import insumo as _insumo_poblacion  # noqa: E402
for _id in ("aluvion_postincendio", "inundacion_hand", "tsunami_cota", "incendio_interfaz",
            "aluvion_pronostico", "inundacion_observada", "propagacion_incendio"):
    _m = MOTORES[_id]
    if all(i.nombre != "poblacion" for i in _m.insumos):
        _m.insumos = list(_m.insumos) + [_insumo_poblacion()]
