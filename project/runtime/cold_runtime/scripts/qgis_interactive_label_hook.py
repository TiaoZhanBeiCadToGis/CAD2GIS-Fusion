"""Portable QGIS project macro for label-first remote-basemap rendering.

This file is embedded into generated QGZ projects by build_qgis_project.py.
It does not add, remove, clone, or replace map layers.  While a remote XYZ
layer is loading, it runs a second, label-only render for the eight business
layers and paints that transparent result over the canvas.  The temporary
canvas item is removed as soon as QGIS completes the normal render.
"""

from qgis.PyQt.QtCore import QTimer
from qgis.PyQt.QtGui import QColor
from qgis.core import (
    Qgis,
    QgsMapRendererParallelJob,
    QgsMapSettings,
    QgsRasterLayer,
    QgsVectorLayer,
)
from qgis.gui import QgsMapCanvasItem
from qgis.utils import iface


_BUSINESS_LAYERS = frozenset(
    ("PTECH", "SITE", "IMB", "BOITE", "INFRASTRUCTURE", "CABLE", "ZPM", "ZNRO")
)
_canvas = None
_overlay = None
_active_job = None
_generation = 0
_main_rendering = False
_connected = False


class _Cad2GisLabelOverlay(QgsMapCanvasItem):
    """A transparent, non-layer canvas item containing labels only."""

    def __init__(self, canvas):
        super().__init__(canvas)
        self._image = None
        self.setZValue(1_000_000)
        self.setVisible(False)

    def set_image(self, image, extent):
        self.setRect(extent)
        self._image = image.copy()
        self.setVisible(True)
        self.update()

    def clear(self):
        self.setVisible(False)
        self._image = None
        self.update()

    def paint(self, painter, option=None, widget=None):
        if painter is None or self._image is None or self._image.isNull():
            return
        painter.drawImage(self.boundingRect(), self._image)


def _label_preview_finished(job, job_generation, extent):
    global _active_job
    if _active_job is job:
        _active_job = None
    if (
        _overlay is not None
        and _main_rendering
        and job_generation == _generation
        and not job.renderedImage().isNull()
    ):
        _overlay.set_image(job.renderedImage(), extent)
        _canvas.scene().update()


def _start_label_preview():
    """Start a cheap PAL pass which skips every feature symbol."""

    global _active_job, _generation, _main_rendering
    if _canvas is None or _overlay is None:
        return
    _generation += 1
    job_generation = _generation
    _main_rendering = False
    _overlay.clear()
    if _active_job is not None and _active_job.isActive():
        _active_job.cancelWithoutBlocking()

    settings = QgsMapSettings(_canvas.mapSettings())
    # When every online XYZ layer is hidden, keep the original fast QGIS path
    # and avoid launching a redundant preview job.
    has_visible_xyz = any(
        isinstance(layer, QgsRasterLayer)
        and layer.providerType() == "wms"
        and "type=xyz" in layer.source().lower()
        for layer in settings.layers()
    )
    if not has_visible_xyz:
        return
    business_layers = [
        layer
        for layer in settings.layers()
        if isinstance(layer, QgsVectorLayer) and layer.name() in _BUSINESS_LAYERS
    ]
    if not business_layers:
        return
    _main_rendering = True
    settings.setLayers(business_layers)
    settings.setBackgroundColor(QColor(0, 0, 0, 0))
    flags = settings.flags()
    flags |= Qgis.MapSettingsFlag.DrawLabeling
    flags |= Qgis.MapSettingsFlag.SkipSymbolRendering
    flags &= ~Qgis.MapSettingsFlag.RenderPartialOutput
    settings.setFlags(flags)

    extent = settings.visibleExtent()
    job = QgsMapRendererParallelJob(settings)
    _active_job = job
    job.finished.connect(
        lambda current_job=job, current_generation=job_generation, current_extent=extent:
        _label_preview_finished(current_job, current_generation, current_extent)
    )
    job.start()


def _normal_render_finished(*_args):
    """Hand display back to QGIS once XYZ and normal PAL rendering finish."""

    global _generation, _main_rendering
    _generation += 1
    _main_rendering = False
    if _overlay is not None:
        _overlay.clear()


def _install():
    global _canvas, _overlay, _connected
    if _connected:
        return
    _canvas = iface.mapCanvas()
    if _canvas is None:
        return
    # These affect rendering only.  The project layer tree and data sources are
    # deliberately untouched, and the online OSM layer remains online.
    _canvas.setParallelRenderingEnabled(True)
    _canvas.setCachingEnabled(True)
    _canvas.setPreviewJobsEnabled(True)
    _canvas.setMapUpdateInterval(100)
    flags = _canvas.mapSettings().flags()
    flags |= Qgis.MapSettingsFlag.RenderPartialOutput
    flags |= Qgis.MapSettingsFlag.DrawLabeling
    _canvas.setMapSettingsFlags(flags)

    _overlay = _Cad2GisLabelOverlay(_canvas)
    _canvas.renderStarting.connect(_start_label_preview)
    _canvas.renderComplete.connect(_normal_render_finished)
    _connected = True
    _canvas.refresh()


def openProject():
    # Defer one event-loop turn so the main QGIS canvas has adopted the project.
    QTimer.singleShot(0, _install)


def saveProject():
    pass


def closeProject():
    global _active_job, _connected, _overlay
    if _active_job is not None and _active_job.isActive():
        _active_job.cancelWithoutBlocking()
    if _canvas is not None and _connected:
        try:
            _canvas.renderStarting.disconnect(_start_label_preview)
            _canvas.renderComplete.disconnect(_normal_render_finished)
        except (TypeError, RuntimeError):
            pass
    if _overlay is not None:
        _overlay.clear()
        if _canvas is not None:
            _canvas.scene().removeItem(_overlay)
    _overlay = None
    _connected = False
