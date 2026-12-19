# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Organización de la interfaz: módulos del menú, etiquetas cortas e iconos (24×24, SVG).
Una sola tabla para el menú Complementos → RiesgoGIS, el botón de la barra y la caja de
herramientas de Processing. Sin dependencias de QGIS (se puede probar fuera de él)."""
import os

DIR_ICONOS = os.path.join(os.path.dirname(__file__), "icons")

# (módulo, icono del submenú, [(id del motor, icono, etiqueta corta en el menú), ...])
MODULOS = [
    ("Incendios forestales", "incendio_menu.svg", [
        ("incendio_interfaz", "incendio_interfaz.svg", "Interfaz urbano-forestal (CONAF)"),
        ("propagacion_incendio", "incendio_propagacion.svg", "Propagación de incendio (Kitral, viento horario)"),
        ("condiciones_72h", "incendio_meteo.svg", "Condiciones meteorológicas y vegetación (pronóstico)"),
    ]),
    ("Tsunamis", "tsunami_menu.svg", [
        ("tsunami_cota", "tsunami_cota.svg", "Susceptibilidad (cota y distancia a la costa)"),
        ("evacuacion_tsunami", "tsunami_evacuacion.svg", "Evacuación peatonal (animación)"),
    ]),
    ("Aluviones e inundaciones", "aluvion_menu.svg", [
        ("aluvion_postincendio", "aluvion_postincendio.svg", "Aluvión post-incendio (USGS M1 + Melton)"),
        ("aluvion_pronostico", "aluvion_pronostico.svg", "Pronóstico de aluvión post-incendio (hora a hora)"),
        ("inundacion_hand", "inundacion_hand.svg", "Inundación fluvial (HAND)"),
        ("cuencas_puntos", "cuencas_puntos.svg", "Cuencas aportantes a puntos críticos"),
        ("inundacion_observada", "inundacion_radar.svg", "Inundación observada con radar (Sentinel-1)"),
    ]),
    ("Análisis integrado y respuesta", "resumen_multiamenaza.svg", [
        ("multiamenaza_manzanas", "resumen_multiamenaza.svg", "Resumen multiamenaza por manzana"),
        ("respuesta_emergencia", "tiempo_emergencia.svg", "Tiempo de respuesta de emergencia"),
        ("oficial_senapred", "oficial_senapred.svg", "Información oficial SENAPRED por elemento expuesto"),
    ]),
]
ICONO_PLUGIN = "riesgogis.svg"
ICONO_SEPARAR = "separar_gpkg.svg"
ICONO_AYUDA = "ayuda_estandar.svg"


def ruta_icono(nombre):
    return os.path.join(DIR_ICONOS, nombre)


def _por_motor():
    return {mid: (mod, ico, etq) for mod, _, items in MODULOS for mid, ico, etq in items}


def modulo_de(motor_id):
    """Nombre del módulo (grupo de Processing) de un motor; None si no está en la tabla."""
    x = _por_motor().get(motor_id)
    return x[0] if x else None


def icono_de(motor_id):
    x = _por_motor().get(motor_id)
    return ruta_icono(x[1] if x else ICONO_PLUGIN)


def id_grupo(nombre):
    """Identificador estable del grupo de Processing (sin tildes ni espacios)."""
    t = nombre.lower()
    for a, b in (("á", "a"), ("é", "e"), ("í", "i"), ("ó", "o"), ("ú", "u"), ("ñ", "n")):
        t = t.replace(a, b)
    return "".join(c if c.isalnum() else "_" for c in t).strip("_")
