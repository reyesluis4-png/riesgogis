# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Punto de entrada único del núcleo: lo usan la CLI y los algoritmos de QGIS."""
import time

from .contexto import Contexto
from .motores import MOTORES
from .salidas import Salida


def ejecutar(motor_id, aoi_ll, carpeta, params=None, fuentes=None, res=30.0, epsg=None,
             log=print, cancelado=None, progreso=None):
    """
    motor_id : id registrado (ver MOTORES)
    aoi_ll   : (oeste, sur, este, norte) WGS84
    params   : parámetros del motor (los omitidos toman su valor por defecto)
    fuentes  : {insumo: spec}; spec = id de adaptador, ruta de archivo,
               dict {'adaptador':..., opciones}, o None/'ninguna' para omitir
    """
    if motor_id not in MOTORES:
        raise ValueError(f"Motor '{motor_id}' no existe. Disponibles: {sorted(MOTORES)}")
    motor = MOTORES[motor_id]
    params = {**motor.parametros_por_defecto(), **(params or {})}
    fuentes = dict(fuentes or {})
    t0 = time.time()
    ctx = Contexto(aoi_ll, carpeta, params, fuentes, res, epsg, log, cancelado, progreso)
    ctx.insumos_motor = {i.nombre: i for i in motor.insumos}
    g = ctx.grilla
    log(f"{motor.titulo} | grilla {g.ancho}x{g.alto} celdas de {g.res:g} m (EPSG:{g.epsg})")
    salida = Salida(ctx, motor_id)
    resultado = motor.ejecutar(ctx, salida)
    ctx.progreso(95)
    resultado.avisos = ctx.avisos + [a for a in resultado.avisos if a not in ctx.avisos]
    fuentes_reg = {i.nombre: fuentes.get(i.nombre, i.adaptador_defecto) for i in motor.insumos}
    salida.cerrar(resultado, params, fuentes_reg)
    ctx.progreso(100)
    log(f"Listo en {time.time() - t0:.0f} s -> {ctx.carpeta}")
    return resultado
