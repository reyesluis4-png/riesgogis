# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
"""Enumeraciones compatibles entre QGIS 3.22 – 3.4x (Qt5) y QGIS 4 (Qt6)."""
from qgis.core import Qgis, QgsProcessing, QgsProcessingParameterDefinition, QgsProcessingParameterNumber


def _get(*caminos):
    for raiz, attrs in caminos:
        obj = raiz
        try:
            for a in attrs.split("."):
                obj = getattr(obj, a)
            return obj
        except AttributeError:
            continue
    raise AttributeError(caminos)


VECTOR_ANY = _get((Qgis, "ProcessingSourceType.VectorAnyGeometry"),
                  (QgsProcessing, "TypeVectorAnyGeometry"))
NUM_DOUBLE = _get((Qgis, "ProcessingNumberParameterType.Double"),
                  (QgsProcessingParameterNumber, "Double"))
NUM_INTEGER = _get((Qgis, "ProcessingNumberParameterType.Integer"),
                   (QgsProcessingParameterNumber, "Integer"))
FLAG_ADVANCED = _get((Qgis, "ProcessingParameterFlag.Advanced"),
                     (QgsProcessingParameterDefinition, "FlagAdvanced"))
