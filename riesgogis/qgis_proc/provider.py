# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Luis Reyes Zuñiga – Vector Geoespacial y colaboradores de RiesgoGIS
import os

from qgis.core import QgsProcessingProvider
from qgis.PyQt.QtGui import QIcon

from ..core import MOTORES
from .algoritmo import AlgoritmoMotor


class RiesgoGISProvider(QgsProcessingProvider):
    def id(self):
        return "riesgogis"

    def name(self):
        return "RiesgoGIS"

    def longName(self):  # noqa: N802
        return "RiesgoGIS – amenazas naturales y exposición"

    def icon(self):
        return QIcon(os.path.join(os.path.dirname(os.path.dirname(__file__)), "icons", "riesgogis.svg"))

    def loadAlgorithms(self):  # noqa: N802
        for motor in MOTORES.values():
            self.addAlgorithm(AlgoritmoMotor(motor))
