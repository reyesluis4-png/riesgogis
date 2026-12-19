# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Simbología de las capas vectoriales de resultados (los rasters usan .qml)."""
from qgis.core import (QgsCategorizedSymbolRenderer, QgsGraduatedSymbolRenderer, QgsLineSymbol,
                       QgsMarkerSymbol, QgsRendererCategory, QgsRendererRange,
                       QgsSingleSymbolRenderer)

COLORES_NIVEL = (("rojo", "#b91c1c", 1.4), ("naranjo", "#f97316", 1.0),
                 ("amarillo", "#facc15", 0.7), ("verde", "#16a34a", 0.35))


def _enum(*caminos):
    """Primer atributo existente entre varias rutas (enums QGIS 3 vs QGIS 4)."""
    import qgis.core as qc
    for c in caminos:
        obj = qc
        try:
            for a in c.split("."):
                obj = getattr(obj, a)
            return obj
        except AttributeError:
            continue
    return None


def _semaforo(layer, campo):
    cats = []
    for valor, color, ancho in COLORES_NIVEL:
        s = QgsLineSymbol.createSimple({"color": color, "width": str(ancho)})
        cats.append(QgsRendererCategory(valor, s, valor.capitalize()))
    layer.setRenderer(QgsCategorizedSymbolRenderer(campo, cats))


def activar_temporal(layer, campo_inicio, campo_fin=None, duracion_h=1.0, cuadro_h=None):
    """Configura la capa para el Controlador Temporal y ajusta el rango del proyecto
    y del controlador del mapa al período de la capa."""
    from qgis.core import QgsDateTimeRange, QgsInterval, QgsProject
    props = layer.temporalProperties()
    if campo_fin is None and campo_inicio:
        modo = _enum("Qgis.VectorTemporalMode.FeatureDateTimeInstantFromField",
                     "QgsVectorLayerTemporalProperties.ModeFeatureDateTimeInstantFromField")
    else:
        modo = _enum("Qgis.VectorTemporalMode.FeatureDateTimeStartAndEndFromFields",
                     "QgsVectorLayerTemporalProperties.ModeFeatureDateTimeStartAndEndFromFields")
    props.setMode(modo)
    props.setStartField(campo_inicio)
    if campo_fin is not None:
        props.setEndField(campo_fin)
    else:
        horas = _enum("Qgis.TemporalUnit.Hours", "QgsUnitTypes.TemporalHours")
        if horas is not None:
            props.setDurationUnits(horas)
        props.setFixedDuration(duracion_h)
    props.setIsActive(True)
    # min/max recorriendo entidades: minimumValue() del proveedor pierde la zona horaria (UTC)
    from qgis.core import QgsFeatureRequest
    idx = layer.fields().indexOf(campo_inicio)
    req = QgsFeatureRequest().setSubsetOfAttributes([idx])
    sin_geom = _enum("Qgis.FeatureRequestFlag.NoGeometry", "QgsFeatureRequest.NoGeometry")
    if sin_geom is not None:
        req.setFlags(sin_geom)
    vmin = vmax = None
    for f in layer.getFeatures(req):
        v = f.attribute(idx)
        if v is None or not hasattr(v, "isValid") or not v.isValid():
            continue
        if vmin is None or v < vmin:
            vmin = v
        if vmax is None or v > vmax:
            vmax = v
    if vmin is None:
        return
    from qgis.PyQt.QtCore import QDateTime, QTime
    vmin = QDateTime(vmin.date(), QTime(vmin.time().hour(), vmin.time().minute(), 0), vmin.timeSpec())
    rango = QgsDateTimeRange(vmin, vmax.addSecs(int(round(duracion_h * 3600))))
    proyecto = QgsProject.instance()
    actual = proyecto.timeSettings().temporalRange()
    if actual.isInfinite() or not actual.begin().isValid():
        proyecto.timeSettings().setTemporalRange(rango)
    else:
        proyecto.timeSettings().setTemporalRange(QgsDateTimeRange(min(actual.begin(), rango.begin()),
                                                                  max(actual.end(), rango.end())))
    try:                                   # solo con interfaz gráfica
        from qgis.utils import iface
        ctl = iface.mapCanvas().temporalController() if iface else None
        if ctl is not None and hasattr(ctl, "setTemporalExtents"):
            ctl.setTemporalExtents(proyecto.timeSettings().temporalRange())
            if cuadro_h is not False:
                ctl.setFrameDuration(QgsInterval((cuadro_h or duracion_h) * 3600))
            animado = _enum("Qgis.TemporalNavigationMode.Animated",
                            "QgsTemporalNavigationObject.Animated")
            if animado is not None:
                ctl.setNavigationMode(animado)
            ctl.setCurrentFrameNumber(0)
    except Exception:
        pass


def _paso_h(layer):
    """Intervalo entre fotos de la capa de personas (campo minuto)."""
    idx = layer.fields().indexOf("minuto")
    vals = set()
    for f in layer.getFeatures():
        vals.add(f.attribute(idx))
        if len(vals) > 2:
            break
    v = sorted(x for x in vals if x is not None)
    return (v[1] - v[0]) / 60 if len(v) > 1 and v[1] > v[0] else 0.5 / 60


def _cauces_aluvion(layer):
    campos = [f.name() for f in layer.fields() if f.name().startswith("p_r15_")]
    if not campos:
        return
    campo = campos[len(campos) // 2]
    tramos = [(None, 0.0, 0.25, "#fecc5c", 0.3, "< 0,25"),
              (None, 0.25, 0.5, "#fd8d3c", 0.5, "0,25 – 0,5"),
              (None, 0.5, 0.75, "#e31a1c", 0.8, "0,5 – 0,75"),
              (None, 0.75, 1.0001, "#67000d", 1.2, "≥ 0,75")]
    rangos = []
    for _, lo, hi, color, ancho, etq in tramos:
        s = QgsLineSymbol.createSimple({"color": color, "width": str(ancho)})
        rangos.append(QgsRendererRange(lo, hi, s, etq))
    layer.setRenderer(QgsGraduatedSymbolRenderer(campo, rangos))


# rásters de dos componentes (este, norte) que se dibujan como flechas en QGIS 4.4 o superior
CAMPOS_VECTORIALES = {"avance_fuego": "#7f1d1d"}


def campo_vectorial(layer, color, banda_x=1, banda_y=2):
    """Flechas con QgsRasterVectorFieldRenderer (QGIS 4.4+). Devuelve False si no existe,
    y la capa queda con el estilo de respaldo de su .qml."""
    import qgis.core as qc
    R = getattr(qc, "QgsRasterVectorFieldRenderer", None)
    if R is None:
        return False
    try:
        from qgis.PyQt.QtGui import QColor
        r = R(layer.dataProvider())
        r.setSourceMode(qc.Qgis.RasterVectorFieldSourceMode.CartesianComponents)
        r.setXBand(banda_x)
        r.setYBand(banda_y)
        s = r.settings()
        s.setSymbology(qc.Qgis.VectorFieldSymbology.Arrows)
        s.setColor(QColor(color))
        s.setLineWidth(0.35)
        s.setOnUserDefinedGrid(True)           # una flecha cada 18 px, a cualquier escala
        s.setUserGridCellWidth(18)
        s.setUserGridCellHeight(18)
        r.setSettings(s)
        layer.setRenderer(r)
        return True
    except Exception:                          # API distinta en una versión futura: queda el respaldo
        return False


def estilizar_capa(layer, nombre, motor):
    import os
    from qgis.core import QgsRasterLayer
    if isinstance(layer, QgsRasterLayer):
        qml = os.path.splitext(layer.source())[0] + ".qml"
        if os.path.exists(qml):
            layer.loadNamedStyle(qml)
        if nombre in CAMPOS_VECTORIALES:
            campo_vectorial(layer, CAMPOS_VECTORIALES[nombre])
        layer.triggerRepaint()
        return
    campos = [f.name() for f in layer.fields()]
    if nombre == "cauces_horario":
        _semaforo(layer, "nivel")
        activar_temporal(layer, "hora")
    elif nombre == "cauces" and "nivel_max" in campos:
        _semaforo(layer, "nivel_max")
    elif nombre == "meteo":
        rangos = []
        for lo, hi, col, tam, etq in ((-1, 0.1, "#e5e7eb", 1.2, "Sin lluvia"), (0.1, 2, "#93c5fd", 2.5, "< 2 mm/h"),
                                      (2, 8, "#3b82f6", 4, "2–8 mm/h"), (8, 20, "#1d4ed8", 6, "8–20 mm/h"),
                                      (20, 1000, "#7c3aed", 8, "> 20 mm/h")):
            rangos.append(QgsRendererRange(lo, hi, QgsMarkerSymbol.createSimple(
                {"name": "circle", "color": col, "outline_color": "#1e293b", "size": str(tam)}), etq))
        layer.setRenderer(QgsGraduatedSymbolRenderer("pp_mm", rangos))
        activar_temporal(layer, "hora")
    elif nombre == "exposicion" and "hora_impacto" in campos:
        s = QgsMarkerSymbol.createSimple({"name": "circle", "color": "#dc2626",
                                          "outline_color": "#ffffff", "size": "2.2"})
        layer.setRenderer(QgsSingleSymbolRenderer(s))
        activar_temporal(layer, "hora_impacto", campo_fin="")     # aparece y queda desde su hora
    elif nombre == "personas" and "estado" in campos:
        cats = []
        for valor, color in (("en casa", "#f59e0b"), ("evacuando", "#dc2626"),
                             ("a salvo", "#16a34a"), ("alcanzado", "#111827")):
            cats.append(QgsRendererCategory(valor, QgsMarkerSymbol.createSimple(
                {"name": "circle", "color": color, "outline_style": "no", "size": "1.6"}), valor.capitalize()))
        layer.setRenderer(QgsCategorizedSymbolRenderer("estado", cats))
        paso = _paso_h(layer)
        activar_temporal(layer, "hora", duracion_h=paso - 2 / 3600, cuadro_h=paso)
    elif nombre == "agua_avance":
        from qgis.core import QgsFillSymbol
        layer.setRenderer(QgsSingleSymbolRenderer(QgsFillSymbol.createSimple(
            {"color": "29,78,216,130", "outline_style": "no"})))
        activar_temporal(layer, "hora", campo_fin="", duracion_h=1 / 60, cuadro_h=False)
    elif nombre == "congestion":
        cats = []
        for valor, color, ancho in (("C", "#facc15", 1.2), ("D", "#f97316", 1.6),
                                    ("E", "#dc2626", 2.0), ("F", "#7f1d1d", 2.4)):
            cats.append(QgsRendererCategory(valor, QgsLineSymbol.createSimple(
                {"color": color, "width": str(ancho), "capstyle": "round"}), f"Nivel {valor}"))
        layer.setRenderer(QgsCategorizedSymbolRenderer("nivel", cats))
        activar_temporal(layer, "hora", duracion_h=58 / 3600, cuadro_h=False)
    elif nombre == "tramos" and "personas" in campos:
        rangos = []
        for lo, hi, col, w, etq in ((0, 50, "#fde68a", 0.4, "< 50 personas"), (50, 200, "#fb923c", 0.8, "50–200"),
                                    (200, 500, "#dc2626", 1.3, "200–500"), (500, 1e9, "#7f1d1d", 1.9, "> 500")):
            rangos.append(QgsRendererRange(lo, hi, QgsLineSymbol.createSimple({"color": col, "width": str(w)}), etq))
        layer.setRenderer(QgsGraduatedSymbolRenderer("personas", rangos))
    elif nombre == "manzanas" and "pct_a_salvo" in campos:
        from qgis.core import QgsFillSymbol
        rangos = []
        for lo, hi, col, etq in ((-1, 50, "#7f1d1d", "< 50 % a salvo"), (50, 80, "#dc2626", "50–80 %"),
                                 (80, 95, "#f59e0b", "80–95 %"), (95, 101, "#16a34a", "≥ 95 %")):
            rangos.append(QgsRendererRange(lo, hi, QgsFillSymbol.createSimple(
                {"color": col, "outline_color": "#334155", "outline_width": "0.15"}), etq))
        r = QgsGraduatedSymbolRenderer("pct_a_salvo", rangos)
        layer.setRenderer(r)
        layer.setOpacity(0.55)
    elif nombre == "frente_fuego" and "minutos" in campos:
        from qgis.core import QgsFillSymbol
        idx = layer.fields().indexOf("minutos")
        vals = sorted({f.attribute(idx) for f in layer.getFeatures()} - {None})
        vmax = max(vals) if vals else 60
        paso = (vals[1] - vals[0]) if len(vals) > 1 else 30
        rampa = ("#fff3b0", "#fdb863", "#f46d43", "#d73027", "#a50026", "#5c0016")
        cortes = [vmax * k / len(rampa) for k in range(len(rampa) + 1)]
        rangos = []
        for k, col in enumerate(rampa):
            lo, hi = cortes[k], cortes[k + 1]
            rangos.append(QgsRendererRange(lo, hi + (1 if k == len(rampa) - 1 else 0), QgsFillSymbol.createSimple(
                {"color": col, "outline_style": "no"}), f"{lo / 60:.1f}–{hi / 60:.1f} h"))
        layer.setRenderer(QgsGraduatedSymbolRenderer("minutos", rangos))
        layer.setOpacity(0.8)
        activar_temporal(layer, "hora", campo_fin="", duracion_h=paso / 60, cuadro_h=paso / 60)
    elif nombre == "multiamenaza" and "indice" in campos:
        from qgis.core import QgsFillSymbol
        rangos = []
        for lo, hi, col, etq in ((-0.5, 0.5, "#f1f5f9", "Sin amenaza"), (0.5, 2.5, "#fde68a", "1–2"),
                                 (2.5, 4.5, "#fb923c", "3–4"), (4.5, 6.5, "#dc2626", "5–6"),
                                 (6.5, 99, "#7f1d1d", "7 o más")):
            rangos.append(QgsRendererRange(lo, hi, QgsFillSymbol.createSimple(
                {"color": col, "outline_color": "#475569", "outline_width": "0.1"}), f"Índice {etq}"))
        layer.setRenderer(QgsGraduatedSymbolRenderer("indice", rangos))
        layer.setOpacity(0.8)
    elif nombre == "respuesta" and "lejos_de_ayuda" in campos:
        from qgis.core import QgsFillSymbol
        campo = next((c for c in ("min_bomberos", "min_salud", "min_policia") if c in campos), None)
        if campo:
            rangos = []
            for lo, hi, col, etq in ((0, 4, "#1a9850", "≤ 4 min"), (4, 8, "#fee08b", "4–8 min"),
                                     (8, 12, "#f46d43", "8–12 min"), (12, 999, "#a50026", "> 12 min")):
                rangos.append(QgsRendererRange(lo, hi, QgsFillSymbol.createSimple(
                    {"color": col, "outline_color": "#475569", "outline_width": "0.1"}), etq))
            layer.setRenderer(QgsGraduatedSymbolRenderer(campo, rangos))
            layer.setOpacity(0.7)
    elif nombre == "isocronas_bomberos":
        rangos = []
        for lo, hi, col, etq in ((0, 4, "#1a9850", "≤ 4 min"), (4, 8, "#fee08b", "4–8 min"),
                                 (8, 12, "#f46d43", "8–12 min"), (12, 999, "#a50026", "> 12 min")):
            rangos.append(QgsRendererRange(lo, hi, QgsLineSymbol.createSimple({"color": col, "width": "0.6"}), etq))
        layer.setRenderer(QgsGraduatedSymbolRenderer("minutos", rangos))
    elif nombre == "servicios" and "tipo" in campos:
        cats = []
        for valor, color, forma in (("bomberos", "#dc2626", "square"), ("salud", "#2563eb", "cross_fill"),
                                    ("policia", "#15803d", "diamond")):
            cats.append(QgsRendererCategory(valor, QgsMarkerSymbol.createSimple(
                {"name": forma, "color": color, "outline_color": "#ffffff", "size": "3.4"}), valor.capitalize()))
        layer.setRenderer(QgsCategorizedSymbolRenderer("tipo", cats))
    elif nombre == "poblacion_expuesta":
        from qgis.core import QgsFillSymbol
        layer.setRenderer(QgsSingleSymbolRenderer(QgsFillSymbol.createSimple(
            {"color": "124,58,237,60", "outline_color": "#7c3aed", "outline_width": "0.3"})))
    elif nombre == "focos" and "estado" in campos:
        cats = []
        for valor, color, forma, tam in (("usado en el reinicio", "#7c2d12", "triangle", "2.6"),
                                         ("alcanzado a tiempo", "#16a34a", "circle", "2.4"),
                                         ("no alcanzado", "#dc2626", "circle", "2.6"),
                                         ("antes del inicio", "#78716c", "triangle", "2.2"),
                                         ("después del período", "#a8a29e", "circle", "2.0")):
            cats.append(QgsRendererCategory(valor, QgsMarkerSymbol.createSimple(
                {"name": forma, "color": color, "outline_color": "#ffffff", "outline_width": "0.2", "size": tam}),
                valor.capitalize()))
        layer.setRenderer(QgsCategorizedSymbolRenderer("estado", cats))
    elif nombre == "area_observada":
        from qgis.core import QgsFillSymbol
        layer.setRenderer(QgsSingleSymbolRenderer(QgsFillSymbol.createSimple(
            {"color": "120,53,15,70", "outline_color": "#7c2d12", "outline_width": "0.6"})))
    elif nombre == "ignicion":
        layer.setRenderer(QgsSingleSymbolRenderer(QgsMarkerSymbol.createSimple(
            {"name": "star", "color": "#dc2626", "outline_color": "#ffffff", "size": "5"})))
    elif nombre == "ventana_laboratorio":
        from qgis.core import QgsFillSymbol
        layer.setRenderer(QgsSingleSymbolRenderer(QgsFillSymbol.createSimple(
            {"style": "no", "outline_color": "#7c3aed", "outline_width": "0.8", "outline_style": "dash"})))
    elif nombre == "encuentro":
        layer.setRenderer(QgsSingleSymbolRenderer(QgsMarkerSymbol.createSimple(
            {"name": "triangle", "color": "#15803d", "outline_color": "#ffffff", "size": "3.2"})))
    elif nombre == "inundacion_observada_pol":
        from qgis.core import QgsFillSymbol
        layer.setRenderer(QgsSingleSymbolRenderer(QgsFillSymbol.createSimple(
            {"color": "2,132,199,140", "outline_color": "#075985", "outline_width": "0.4"})))
    elif nombre == "cauces":
        if motor == "aluvion_postincendio":
            _cauces_aluvion(layer)
        else:
            s = QgsLineSymbol.createSimple({"color": "#2563eb", "width": "0.4"})
            layer.setRenderer(QgsSingleSymbolRenderer(s))
    elif nombre.startswith("senapred_"):
        from qgis.core import QgsFillSymbol
        relleno = {"senapred_evacuacion": "251,146,60", "senapred_peligro_volcanico": "220,38,38",
                   "senapred_recurrencia_incendios": "234,88,12"}
        if nombre in relleno:
            c = relleno[nombre]
            layer.setRenderer(QgsSingleSymbolRenderer(QgsFillSymbol.createSimple(
                {"color": c + ",50", "outline_color": c + ",255", "outline_width": "0.4"})))
        else:
            punto = {"senapred_puntos_encuentro": ("#16a34a", "circle"), "senapred_volcanes": ("#7f1d1d", "triangle")}
            col, forma = punto.get(nombre, ("#1d4ed8", "circle"))
            layer.setRenderer(QgsSingleSymbolRenderer(QgsMarkerSymbol.createSimple(
                {"name": forma, "color": col, "outline_color": "#ffffff", "size": "3.2"})))
    elif nombre == "exposicion_oficial":
        cats = [QgsRendererCategory(v, QgsMarkerSymbol.createSimple(
            {"name": "circle", "color": c, "outline_color": "#ffffff", "size": "3"}), etq)
            for v, c, etq in (("Dentro", "#dc2626", "Dentro del área de evacuación por tsunami"),
                              ("Fuera", "#2563eb", "Fuera del área de evacuación"),
                              (None, "#78716c", "Sin información de tsunami"))]
        layer.setRenderer(QgsCategorizedSymbolRenderer("tsunami_evacuacion", cats))
    elif nombre == "cuencas_aportantes":
        from qgis.core import QgsFillSymbol
        cats = []
        for valor, color in (("Flujo de detritos", "185,28,28"), ("Crecida con detritos", "249,115,22"),
                             ("Crecida (agua)", "37,99,235"), ("Sin dato", "120,113,108")):
            cats.append(QgsRendererCategory(valor, QgsFillSymbol.createSimple(
                {"color": color + ",45", "outline_color": color + ",255", "outline_width": "0.5"}), valor))
        layer.setRenderer(QgsCategorizedSymbolRenderer("clase_melton", cats))
    elif nombre == "salidas_ajustadas":
        cats = [QgsRendererCategory(v, QgsMarkerSymbol.createSimple(
            {"name": "circle", "color": c, "outline_color": "#ffffff", "size": "3"}), etq)
            for v, c, etq in (("ok", "#dc2626", "Con cuenca"), ("sin_cauce", "#a8a29e", "Sin cauce cercano"),
                              ("sin_dato", "#57534e", "Sin dato de elevación"))]
        layer.setRenderer(QgsCategorizedSymbolRenderer("estado", cats))
    elif nombre == "exposicion":
        s = QgsMarkerSymbol.createSimple({"name": "circle", "color": "#dc2626",
                                          "outline_color": "#ffffff", "size": "2"})
        layer.setRenderer(QgsSingleSymbolRenderer(s))
    layer.triggerRepaint()
