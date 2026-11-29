# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""RiesgoGIS — complemento QGIS para análisis de amenazas naturales y exposición."""


def classFactory(iface):  # noqa: N802 (nombre exigido por QGIS)
    from .plugin import RiesgoGISPlugin
    return RiesgoGISPlugin(iface)
