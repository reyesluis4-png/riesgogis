# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Estilos QML para que QGIS cargue los rasters ya simbolizados (archivo .qml
junto al .tif: QGIS lo aplica como estilo por defecto al abrir la capa)."""
from xml.sax.saxutils import quoteattr

_CAB = ("<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'>\n"
        "<qgis version=\"3.22.0\" styleCategories=\"AllStyleCategories\">\n<pipe>\n")
_PIE = "</pipe>\n<blendMode>0</blendMode>\n</qgis>\n"


def _hex_a_rgba(c, alfa=255):
    c = c.lstrip("#")
    return f"{int(c[0:2], 16)},{int(c[2:4], 16)},{int(c[4:6], 16)},{alfa}"


def qml_raster(items, tipo="INTERPOLATED", opacidad=1.0, banda=1):
    """items: lista de (valor, '#rrggbb', etiqueta). tipo: INTERPOLATED | EXACT | DISCRETE."""
    vmin, vmax = items[0][0], items[-1][0]
    filas = "\n".join(
        f'          <item alpha="255" value="{v}" label={quoteattr(str(l))} color="{c}"/>'
        for v, c, l in items)
    return (_CAB +
            f'  <rasterrenderer type="singlebandpseudocolor" band="{banda}" opacity="{opacidad}" '
            f'alphaBand="-1" classificationMin="{vmin}" classificationMax="{vmax}" nodataColor="">\n'
            '    <rastershader>\n'
            f'      <colorrampshader colorRampType="{tipo}" classificationMode="1" clip="0" '
            f'minimumValue="{vmin}" maximumValue="{vmax}" labelPrecision="2">\n'
            f'{filas}\n'
            '      </colorrampshader>\n'
            '    </rastershader>\n'
            '  </rasterrenderer>\n' + _PIE)


ESTILOS = {
    "probabilidad": (qml_raster, dict(items=[(0, "#ffffb2", "0"), (0.25, "#fecc5c", "0,25"),
                                              (0.5, "#fd8d3c", "0,5"), (0.75, "#e31a1c", "0,75"),
                                              (1, "#67000d", "1")])),
    "severidad": (qml_raster, dict(items=[(1, "#fde68a", "Baja"), (2, "#f59e0b", "Moderada-baja"),
                                           (3, "#dc2626", "Moderada-alta"), (4, "#7f1d1d", "Alta")],
                                    tipo="EXACT")),
    "zona": (qml_raster, dict(items=[(1, "#0ea5e9", "Zona de impacto")], tipo="EXACT", opacidad=0.6)),
    "oficial": (qml_raster, dict(items=[(1, "#7c3aed", "Peligro oficial")], tipo="EXACT", opacidad=0.45)),
    "incendio": (qml_raster, dict(items=[(1, "#fef3c7", "Baja"), (2, "#fbbf24", "Media"),
                                          (3, "#ea580c", "Alta"), (4, "#7f1d1d", "Muy alta")],
                                   tipo="EXACT", opacidad=0.75)),
    "combustible": (qml_raster, dict(items=[(0, "#f5f5f4", "0"), (0.3, "#d9f99d", "0,3"),
                                             (0.6, "#65a30d", "0,6"), (0.8, "#a16207", "0,8"),
                                             (1, "#7c2d12", "1")])),
    "ndmi": (qml_raster, dict(items=[(-0.4, "#7f1d1d", "Muy seca"), (-0.1, "#f59e0b", "Seca"),
                                      (0.1, "#fef08a", "Media"), (0.3, "#4ade80", "Húmeda"),
                                      (0.5, "#166534", "Muy húmeda")])),
    "sar": (qml_raster, dict(items=[(-25, "#000000", "-25 dB"), (-15, "#4b5563", "-15"),
                                     (-8, "#9ca3af", "-8"), (0, "#ffffff", "0 dB")])),
    "cambio_db": (qml_raster, dict(items=[(-10, "#1e3a8a", "−10 dB (oscurece)"), (-3, "#93c5fd", "−3"),
                                           (0, "#f8fafc", "0"), (3, "#fca5a5", "+3"),
                                           (10, "#7f1d1d", "+10 dB (aclara)")])),
    "zona_segura": (qml_raster, dict(items=[(1, "#16a34a", "Zona segura")], tipo="EXACT", opacidad=0.35)),
    "agua": (qml_raster, dict(items=[(1, "#64748b", "Agua permanente")], tipo="EXACT", opacidad=0.6)),
    "inundado": (qml_raster, dict(items=[(1, "#0284c7", "Inundación observada")], tipo="EXACT", opacidad=0.8)),
    "susceptibilidad": (qml_raster, dict(items=[(1, "#fde68a", "Baja"), (2, "#f97316", "Media"),
                                                 (3, "#b91c1c", "Alta"), (4, "#7c3aed", "Oficial")],
                                          tipo="EXACT", opacidad=0.75)),
    "elevacion": (qml_raster, dict(items=[(0, "#1a9850", "0"), (200, "#a6d96a", "200"),
                                           (500, "#fee08b", "500"), (1000, "#d73027", "1000"),
                                           (2500, "#ffffff", "2500")])),
    "hand": (qml_raster, dict(items=[(0, "#08306b", "0 m"), (2, "#2171b5", "2"),
                                      (5, "#6baed6", "5"), (10, "#c6dbef", "10"),
                                      (20, "#f7fbff", "20+")])),
    "dnbr": (qml_raster, dict(items=[(-0.25, "#1a9850", "-0,25"), (0.1, "#ffffbf", "0,1"),
                                      (0.27, "#fdae61", "0,27"), (0.66, "#d7191c", "0,66"),
                                      (1.0, "#4d0000", "1,0")])),
}


def escribir_qml(ruta_tif, estilo):
    if estilo not in ESTILOS:
        return None
    fn, kw = ESTILOS[estilo]
    ruta = ruta_tif.rsplit(".", 1)[0] + ".qml"
    with open(ruta, "w", encoding="utf-8") as f:
        f.write(fn(**kw))
    return ruta


def _estilo_kitral():
    from .fuego import KITRAL, NOMBRE_NC, NO_COMBUSTIBLE, AGUA, URBANO
    items = [(k, "#%02x%02x%02x" % v[3], f"{v[0]} {v[1]}") for k, v in sorted(KITRAL.items())]
    items += [(NO_COMBUSTIBLE, "#cbd5e1", NOMBRE_NC[NO_COMBUSTIBLE]), (AGUA, "#7dd3fc", NOMBRE_NC[AGUA]),
              (URBANO, "#94a3b8", "Urbano")]
    return qml_raster, dict(items=items, tipo="EXACT", opacidad=0.8)


ESTILOS["kitral"] = _estilo_kitral()
ESTILOS["llegada_fuego"] = (qml_raster, dict(items=[(0, "#fff7bc", "0 h"), (60, "#fec44f", "1 h"),
                                                    (180, "#fe9929", "3 h"), (360, "#d95f0e", "6 h"),
                                                    (720, "#993404", "12 h"), (1440, "#4a1500", "24 h")],
                                             opacidad=0.85))
ESTILOS["probabilidad_quema"] = (qml_raster, dict(items=[(0.1, "#fee8c8", "10 %"), (0.3, "#fdbb84", "30 %"),
                                                         (0.5, "#fc8d59", "50 %"), (0.7, "#e34a33", "70 %"),
                                                         (1.0, "#b30000", "100 %")], opacidad=0.8))
ESTILOS["velocidad_fuego"] = (qml_raster, dict(items=[(0, "#ffffcc", "0 m/min"), (5, "#fed976", "5"),
                                                      (20, "#fd8d3c", "20"), (50, "#e31a1c", "50"),
                                                      (100, "#800026", "100 m/min")]))
ESTILOS["validacion_fuego"] = (qml_raster, dict(items=[(1, "#16a34a", "Simulado y quemado"),
                                                       (2, "#f59e0b", "Solo simulado"),
                                                       (3, "#7c3aed", "Solo quemado (real)")],
                                                tipo="EXACT", opacidad=0.75))
ESTILOS["puntos_aguas_abajo"] = (qml_raster, dict(items=[(1, "#bfdbfe", "1 punto"), (2, "#60a5fa", "2 puntos"),
                                                         (4, "#2563eb", "3–4 puntos"),
                                                         (65535, "#1e3a8a", "5 o más puntos")],
                                                  tipo="DISCRETE", opacidad=0.6))
# respaldo para QGIS < 4.4 (sin representación de campo vectorial): velocidad en la banda 3
ESTILOS["avance_fuego"] = (qml_raster, dict(items=ESTILOS["velocidad_fuego"][1]["items"], banda=3))
