"""Native, editable review drawings from one detached engineering snapshot.

Run on the QGIS application thread. The caller supplies the eight portable
project layers and owns snapshot/assurance freshness checks. This module changes
only the supplied project's layout collection; feature data and layer styles are
never changed. No remote background maps or external artwork are used.
"""
from collections import Counter
from datetime import datetime
import math
from pathlib import Path

from qgis.PyQt.QtCore import QStandardPaths, QThread, Qt
from qgis.PyQt.QtGui import QColor, QFont, QFontDatabase, QFontMetricsF
from qgis.core import (
    Qgis, QgsApplication, QgsCoordinateReferenceSystem, QgsCoordinateTransform,
    QgsFillSymbol, QgsLayoutExporter, QgsLayoutItemLabel, QgsLayoutItemLegend,
    QgsLayoutItemMap, QgsLayoutItemPage, QgsLayoutItemScaleBar, QgsLayoutItemShape,
    QgsLayoutPoint, QgsLayoutSize, QgsMapLayerLegendUtils, QgsMapLayerStyle,
    QgsLegendRenderer, QgsPalLayerSettings, QgsPathResolver, QgsPrintLayout, QgsReadWriteContext, QgsRectangle,
    QgsTextBufferSettings, QgsTextFormat, QgsVectorLayerSimpleLabeling,
)


ROLES = ('SITE', 'BOITE', 'PTECH', 'IMB', 'CABLE', 'INFRASTRUCTURE', 'ZPM', 'ZNRO')
INK = '#193244'
MUTED = '#586977'
LINE = '#bac6cd'
PALE = '#eff3f5'
AMBER = '#8e4e16'
FONT = 'Microsoft YaHei'


def _ensure_fonts():
    # Windows Qt's offscreen platform has an empty system font database. Load
    # installed fonts explicitly in that case; a normal desktop needs no change.
    if not QFontDatabase().families():
        for directory in QStandardPaths.standardLocations(QStandardPaths.FontsLocation):
            for filename in ('arial.ttf', 'arialbd.ttf', 'msyh.ttc', 'msyhbd.ttc'):
                path = Path(directory) / filename
                if path.is_file():
                    QFontDatabase.addApplicationFont(str(path))
        if not QFontDatabase().families():
            raise RuntimeError('DRAWING_NO_RENDERABLE_FONTS')


def _value(value, fallback='Not supplied'):
    if value is None or value == '':
        return fallback
    return ' '.join(str(value).split())


def _number(value, decimals=0, suffix=''):
    try:
        value = float(value)
        if math.isfinite(value):
            return f'{value:,.{decimals}f}' + suffix
    except (TypeError, ValueError):
        pass
    return 'Unknown'


def _font(size, bold=False):
    font = QFont(FONT)
    font.setPointSizeF(size)
    font.setBold(bold)
    return font


def _wrap(text, width, size, max_lines=None):
    """Wrap by measured glyph width, including metadata containing CJK text."""
    font = _font(size)
    # Convert Qt's screen metric to a device independent point width.
    probe = QFont(font)
    probe.setPixelSize(100)
    metrics = QFontMetricsF(probe)
    limit = max(1, width * 72 / 25.4 * 100 / size)
    lines = []
    for paragraph in str(text).splitlines() or ['']:
        current = ''
        for character in paragraph:
            if current and metrics.horizontalAdvance(current + character) > limit:
                split = current.rfind(' ')
                if split > len(current) // 2:
                    lines.append(current[:split].rstrip())
                    current = current[split + 1:] + character
                else:
                    lines.append(current.rstrip())
                    current = character.lstrip()
            else:
                current += character
        lines.append(current.rstrip())
    if max_lines is not None and len(lines) > max_lines:
        lines = lines[:max_lines]
        while lines[-1] and metrics.horizontalAdvance(lines[-1] + '...') > limit:
            lines[-1] = lines[-1][:-1]
        lines[-1] = lines[-1].rstrip() + '...'
    return '\n'.join(lines)


def _label(layout, text, x, y, width, height, size=8, bold=False,
           color=INK, page=0, align=Qt.AlignLeft, max_lines=None):
    item = QgsLayoutItemLabel(layout)
    item.setText(_wrap(text, width - 1, size, max_lines))
    fmt = QgsTextFormat()
    fmt.setFont(_font(size, bold))
    fmt.setSize(size)
    fmt.setColor(QColor(color))
    item.setTextFormat(fmt)
    item.setMargin(0)
    item.setHAlign(align)
    item.setVAlign(Qt.AlignTop if height > 20 else Qt.AlignVCenter)
    layout.addLayoutItem(item)
    item.attemptMove(QgsLayoutPoint(x, y), page=page)
    item.attemptResize(QgsLayoutSize(width, height))
    return item


def _box(layout, x, y, width, height, page=0, fill='#ffffff', stroke=LINE):
    item = QgsLayoutItemShape(layout)
    item.setShapeType(QgsLayoutItemShape.Rectangle)
    item.setSymbol(QgsFillSymbol.createSimple({
        'color': fill, 'outline_color': stroke, 'outline_width': '0.18',
        'joinstyle': 'miter',
    }))
    layout.addLayoutItem(item)
    item.attemptMove(QgsLayoutPoint(x, y), page=page)
    item.attemptResize(QgsLayoutSize(width, height))
    return item


def _section(layout, text, x, y, width, page=0):
    _box(layout, x, y, width, 7, page, PALE, PALE)
    _label(layout, text, x + 2, y, width - 4, 7, 8, True, page=page)


def _row(layout, title, value, x, y, width, page=0, size=7.4):
    _label(layout, title, x, y, width * .65, 6, size, color=MUTED, page=page)
    _label(layout, value, x + width * .65, y, width * .35, 6,
           size, True, page=page, align=Qt.AlignRight)


def _header(layout, title, subtitle, metadata, page):
    _label(layout, 'FIBERWEAVE / ENGINEERING REVIEW', 10, 8, 290, 6, 8, True, page=page)
    _label(layout, title, 10, 16, 295, 12, 15, True, page=page, max_lines=1)
    _label(layout, subtitle, 10, 30, 295, 7, 8, color=MUTED, page=page, max_lines=1)
    _box(layout, 310, 10, 100, 25, page, '#fff8ef', '#d7b68d')
    _label(layout, 'DRAFT REVIEW ONLY', 313, 12, 94, 7, 9.3, True,
           AMBER, page)
    _label(layout, 'NOT FOR CONSTRUCTION', 313, 21, 94, 7, 10, True,
           AMBER, page)
    _box(layout, 10, 39, 400, .25, page, INK, INK)


def _footer(layout, fingerprint, page):
    _box(layout, 10, 275, 400, .2, page, LINE, LINE)
    _label(layout, 'Snapshot SHA-256: ' + fingerprint, 10, 278, 347, 5,
           6.2, color=MUTED, page=page, max_lines=1)
    _label(layout, f'A3  |  SHEET {page + 1} / 2', 357, 278, 53, 5,
           7, True, page=page, align=Qt.AlignRight)
    _label(layout, 'Review evidence only. Field survey, engineering verification and formal approval remain required.',
           10, 285, 400, 4, 6.4, color=MUTED, page=page)


def _map_extent(project, layers, crs):
    extent = None
    for layer in layers.values():
        if not layer.isValid() or not layer.crs().isValid():
            raise ValueError('DRAWING_INVALID_LAYER_OR_CRS: ' + layer.name())
        if not layer.featureCount():
            continue
        layer.updateExtents()
        bounds = QgsCoordinateTransform(layer.crs(), crs, project).transformBoundingBox(layer.extent())
        if not all(math.isfinite(v) for v in (bounds.xMinimum(), bounds.xMaximum(), bounds.yMinimum(), bounds.yMaximum())):
            raise ValueError('DRAWING_NONFINITE_EXTENT: ' + layer.name())
        if extent is None:
            extent = QgsRectangle(bounds)
        else:
            extent.combineExtentWith(bounds)
    if extent is None:
        raise ValueError('DRAWING_EMPTY_LAYERS')
    # A nonzero extent also supports a one-site initial design.
    if extent.width() < 10 or extent.height() < 10:
        center = extent.center()
        width, height = max(10, extent.width()), max(10, extent.height())
        extent = QgsRectangle(center.x() - width / 2, center.y() - height / 2,
                              center.x() + width / 2, center.y() + height / 2)
    extent.scale(1.12)
    return extent


def _label_overrides(layers):
    overrides = {}
    for role, layer in layers.items():
        copy = layer.clone()
        # Limit labels to network sites and devices; the source renderer remains
        # intact and the temporary style is stored only on this layout map.
        enabled = role in ('SITE', 'BOITE') and 'CODE' in copy.fields().names()
        if enabled:
            settings = QgsPalLayerSettings()
            settings.fieldName = 'CODE'
            settings.isExpression = False
            settings.limitNumLabels = True
            settings.maxNumLabels = 35
            settings.priority = 8 if role == 'SITE' else 5
            settings.dist = 1.2
            fmt = QgsTextFormat()
            fmt.setFont(_font(6.8))
            fmt.setSize(6.8)
            fmt.setColor(QColor(INK))
            buffer = QgsTextBufferSettings()
            buffer.setEnabled(True)
            buffer.setSize(.65)
            buffer.setColor(QColor('white'))
            fmt.setBuffer(buffer)
            settings.setFormat(fmt)
            copy.setLabeling(QgsVectorLayerSimpleLabeling(settings))
        copy.setLabelsEnabled(enabled)
        style = QgsMapLayerStyle()
        style.readFromLayer(copy)
        overrides[layer.id()] = style.xmlData()
    return overrides


def _table(layout, headings, rows, x, y, widths, page=1, height=9, size=8):
    _box(layout, x, y, sum(widths), 9, page, INK, INK)
    offset = x
    for text, width in zip(headings, widths):
        _label(layout, text, offset + 2, y, width - 4, 9,
               size, True, '#ffffff', page, max_lines=1)
        offset += width
    for index, row in enumerate(rows):
        row_y = y + 9 + index * height
        _box(layout, x, row_y, sum(widths), height, page,
             '#f4f6f7' if index % 2 == 0 else '#ffffff', '#d8e0e4')
        offset = x
        for value, width in zip(row, widths):
            _label(layout, _value(value, '-'), offset + 2, row_y + 1,
                   width - 4, height - 2, size, page=page,
                   max_lines=max(1, int((height - 2) / (size * .42))))
            offset += width


def create_review_layout(project, layers, snapshot, assurance, metadata, output_directory):
    """Add a two-page editable A3 layout and export PDF, first-page PNG and QPT.

    Return relative filenames and absolute paths. Failure raises a descriptive
    exception; the caller must not mark a package complete on partial exports.
    """
    app = QgsApplication.instance()
    if app is None or QThread.currentThread() != app.thread():
        raise RuntimeError('DRAWING_REQUIRES_QGIS_MAIN_THREAD')
    _ensure_fonts()
    if set(layers) != set(ROLES):
        raise ValueError('DRAWING_REQUIRES_EIGHT_CANONICAL_LAYERS')
    crs = QgsCoordinateReferenceSystem(snapshot.get('crs', ''))
    if not crs.isValid() or crs.mapUnits() != Qgis.DistanceUnit.Meters:
        raise ValueError('DRAWING_REQUIRES_METRIC_CRS')
    fingerprint = _value(snapshot.get('fingerprint'), '')
    if len(fingerprint) != 64:
        raise ValueError('DRAWING_REQUIRES_SNAPSHOT_FINGERPRINT')
    if assurance.get('fingerprint', fingerprint) != fingerprint:
        raise ValueError('DRAWING_ASSURANCE_FINGERPRINT_MISMATCH')
    output_directory = Path(output_directory).resolve()
    output_directory.mkdir(parents=True, exist_ok=True)
    metadata = metadata or {}
    title = _value(metadata.get('project_name') or metadata.get('title') or
                   metadata.get('name') or project.title(), 'Fiber network review')
    revision = _value(metadata.get('revision'), 'P01')
    date = _value(metadata.get('date') or metadata.get('created_at'), datetime.now().strftime('%Y-%m-%d'))[:19]
    number = _value(metadata.get('drawing_number'), 'FW-REVIEW-001')
    network = assurance.get('network_summary') or {}
    quantity = assurance.get('quantities') or {}
    quantities = quantity.get('summary') or {}
    findings = assurance.get('findings') or []
    counts = Counter(row.get('role') for row in snapshot.get('objects', []))
    severities = Counter(row.get('severity', 'REVIEW') for row in findings)
    status = _value(assurance.get('status'), 'REVIEW_REQUIRED')
    layout = QgsPrintLayout(project)
    layout.initializeDefaults()
    base_name = 'FiberWeave Review ' + revision
    name, index = base_name, 2
    while project.layoutManager().layoutByName(name) is not None:
        name = base_name + f' ({index})'
        index += 1
    layout.setName(name)
    layout.setCustomProperty('fiberweave/input_fingerprint', fingerprint)
    layout.setCustomProperty('fiberweave/release_kind', 'DRAFT_REVIEW_ONLY')
    layout.renderContext().setDpi(200)
    layout.pageCollection().pages()[0].setPageSize('A3', QgsLayoutItemPage.Landscape)
    second = QgsLayoutItemPage(layout)
    second.setPageSize('A3', QgsLayoutItemPage.Landscape)
    layout.pageCollection().addPage(second)

    _header(layout, title, 'Network overview / editable review drawing', metadata, 0)
    _footer(layout, fingerprint, 0)
    map_item = QgsLayoutItemMap(layout)
    layout.addLayoutItem(map_item)
    map_item.attemptMove(QgsLayoutPoint(10, 44))
    map_item.attemptResize(QgsLayoutSize(290, 220))
    map_item.setId('fiberweave_review_map')
    map_item.setCrs(crs)
    map_item.setLayers([layers[role] for role in ROLES])
    map_item.setKeepLayerSet(True)
    map_item.setLayerStyleOverrides(_label_overrides(layers))
    map_item.setKeepLayerStyles(True)
    map_item.setMapRotation(0)
    map_item.setBackgroundEnabled(True)
    map_item.setBackgroundColor(QColor('white'))
    map_item.setFrameEnabled(True)
    map_item.setFrameStrokeColor(QColor(LINE))
    map_item.zoomToExtent(_map_extent(project, layers, crs))
    # Choose a conventional denominator that fits the full project extent.
    power = 10 ** math.floor(math.log10(max(map_item.scale(), 1)))
    map_item.setScale(next(s * power for s in (1, 2, 2.5, 5, 10) if s * power >= map_item.scale()))
    layout.setReferenceMap(map_item)

    # Native north indicator. Map rotation is fixed to grid north; wording is
    # explicit rather than implying geodetic true north in a projected CRS.
    _box(layout, 282, 48, 13, 24, fill='#ffffff', stroke='#ffffff')
    arrow = QgsLayoutItemShape(layout)
    arrow.setShapeType(QgsLayoutItemShape.Triangle)
    arrow.setSymbol(QgsFillSymbol.createSimple({'color': INK, 'outline_color': INK}))
    layout.addLayoutItem(arrow)
    arrow.attemptMove(QgsLayoutPoint(286, 57))
    arrow.attemptResize(QgsLayoutSize(5, 10))
    _label(layout, 'N', 284, 49, 9, 7, 10, True, align=Qt.AlignHCenter)
    _label(layout, 'GRID', 281, 68, 15, 4, 5.5, color=MUTED, align=Qt.AlignHCenter)
    _box(layout, 14, 247, 94, 13, fill='#ffffff', stroke='#ffffff')
    bar = QgsLayoutItemScaleBar(layout)
    bar.setStyle('Single Box')
    bar.setLinkedMap(map_item)
    bar.applyDefaultSize()
    bar.setUnits(Qgis.DistanceUnit.Meters)
    bar.setUnitsPerSegment(_nice_interval(map_item.extent().width() * .055))
    bar.setNumberOfSegments(3)
    bar.setNumberOfSegmentsLeft(0)
    bar.setUnitLabel('m')
    bar.setHeight(1.6)
    fmt = QgsTextFormat()
    fmt.setFont(_font(6.4))
    fmt.setSize(6.4)
    fmt.setColor(QColor(INK))
    bar.setTextFormat(fmt)
    layout.addLayoutItem(bar)
    bar.attemptMove(QgsLayoutPoint(17, 249))

    _section(layout, 'DRAWING REGISTER', 307, 44, 103)
    _label(layout, status, 309, 54, 99, 7, 10, True, AMBER, max_lines=1)
    _row(layout, 'Drawing', number, 309, 63, 99, size=6.8)
    _row(layout, 'Revision', revision, 309, 69, 99)
    _row(layout, 'Date', date[:10], 309, 75, 99)
    _row(layout, 'Metric CRS', crs.authid(), 309, 81, 99)
    _row(layout, 'A3 scale', '1 : ' + _number(map_item.scale()), 309, 87, 99)
    _row(layout, 'Prepared by', _value(metadata.get('author'), 'Not assigned'), 309, 93, 99, size=6.4)
    _section(layout, 'CURRENT SNAPSHOT', 307, 99, 103)
    metrics = [
        ('Assets / network roots', f'{sum(counts[r] for r in ROLES)} / ' + _number(network.get('roots'))),
        ('Premises with rooted path', _number(network.get('connected_premises')) + ' / ' + _number(network.get('premises', counts['IMB']))),
        ('Cable geometry', _number(quantities.get('cable_installation_length_m'), 1, ' m')),
        ('Infrastructure geometry', _number(quantities.get('infrastructure_length_m'), 1, ' m')),
        ('Known households', _number(quantities.get('known_households'))),
        ('Premises / unknown households', _number(quantities.get('households_unknown_premises'))),
        ('Blockers / review findings', f'{severities["BLOCKER"]} / {severities["REVIEW"]}'),
    ]
    for index, (label, value) in enumerate(metrics):
        _row(layout, label, value, 309, 108 + index * 6, 99, size=7)
    _section(layout, 'LAYER LEGEND', 307, 156, 103)
    legend = QgsLayoutItemLegend(layout)
    legend.setTitle('')
    legend.setLinkedMap(map_item)
    legend.setAutoUpdateModel(False)
    legend.model().rootGroup().clear()
    for role in ROLES:
        node = legend.model().rootGroup().addLayer(layers[role])
        node.setCustomProperty('legend/title-label', role)
        original = legend.model().layerOriginalLegendNodes(node)
        # Rule renderers may start with a group-only row. Use their first actual
        # symbol, and identify it as the canonical layer rather than a subtype.
        first = next((i for i, entry in enumerate(original)
                      if hasattr(entry, 'symbol') and entry.symbol() is not None), 0)
        QgsMapLayerLegendUtils.setLegendNodeOrder(node, [first])
        QgsMapLayerLegendUtils.setLegendNodeUserLabel(node, first, role)
        QgsLegendRenderer.setNodeLegendStyle(node, Qgis.LegendComponent.Hidden)
        legend.model().refreshLayerLegend(node)
    legend.setSymbolWidth(8)
    legend.setSymbolHeight(2.4)
    legend.setBoxSpace(1)
    legend.setColumnCount(1)
    for component in (Qgis.LegendComponent.Title, Qgis.LegendComponent.Group,
                      Qgis.LegendComponent.Subgroup, Qgis.LegendComponent.SymbolLabel):
        fmt = QgsTextFormat()
        fmt.setFont(_font(6.7))
        fmt.setSize(6.7)
        fmt.setColor(QColor(INK))
        legend.rstyle(component).setTextFormat(fmt)
        legend.setStyleMargin(component, .6)
    layout.addLayoutItem(legend)
    legend.attemptMove(QgsLayoutPoint(309, 165))
    legend.attemptResize(QgsLayoutSize(97, 42))
    _section(layout, 'REVIEW LIMITATIONS', 307, 216, 103)
    _label(layout,
        'Topology indicates evidenced connections only. Known household totals exclude premises with unknown demand.\n'
        'Power crossings, optical loss budget and common-risk route independence are NOT ASSESSED.\n'
        'No basemap, field survey or construction approval is implied.',
        309, 225, 99, 39, 7.1, color=MUTED, max_lines=10)
    _label(layout, 'Canonical layers only. Source geometries preserved. Labels limited to SITE and BOITE.',
           10, 266, 290, 5, 6.4, color=MUTED)

    _header(layout, title, 'Review register / quantity and issue summary', metadata, 1)
    _footer(layout, fingerprint, 1)
    _section(layout, 'ASSET REGISTER', 10, 44, 120, 1)
    _table(layout, ('Layer', 'Objects'), [(role, str(counts[role])) for role in ROLES],
           10, 54, (80, 40), height=8)
    _section(layout, 'MEASURED QUANTITIES AND DEMAND', 140, 44, 270, 1)
    quantity_rows = [
        ('Cable full geometry', _number(quantities.get('cable_installation_length_m'), 2, ' m'), 'One full cable geometry per UUID'),
        ('Infrastructure full geometry', _number(quantities.get('infrastructure_length_m'), 2, ' m'), 'One physical carrier per UUID'),
        ('Premises', _number(quantities.get('premises', counts['IMB'])), 'Explicit IMB records'),
        ('Premises with rooted path', _number(quantities.get('connected_premises', network.get('connected_premises'))), 'Evidenced path, not optical acceptance'),
        ('Known households', _number(quantities.get('known_households')), 'Explicit nonnegative NB_LOC_TOT only'),
        ('Unknown demand premises', _number(quantities.get('households_unknown_premises')), 'Excluded from known household subtotal'),
        ('Known households on rooted paths', _number(quantities.get('connected_known_households')), 'Excludes unknown household counts'),
        ('Quantity interpretation', _value(quantities.get('interpretation'), 'Not assessed'), 'See quantity schedule for full detail'),
    ]
    _table(layout, ('Quantity', 'Value', 'Basis / boundary'), quantity_rows,
           140, 54, (83, 62, 125), height=8, size=7)
    _section(layout, 'FINDINGS BY RULE', 10, 137, 250, 1)
    groups = Counter((f.get('severity', 'REVIEW'), f.get('rule_id', 'UNSPECIFIED')) for f in findings)
    grouped = sorted(groups.items(), key=lambda row: (row[0][0] != 'BLOCKER', -row[1], row[0][1]))
    rows = [(severity, rule, str(count)) for (severity, rule), count in grouped[:10]]
    if not rows:
        rows = [('REVIEW', 'No findings recorded; limitations still apply', '0')]
    _table(layout, ('Severity', 'Rule', 'Count'), rows, 10, 147, (34, 191, 25),
           height=8, size=7)
    remainder = len(grouped) - len(rows)
    _label(layout, (f'{remainder} additional rules omitted here. ' if remainder > 0 else '') +
           'Object UUIDs, evidence and recommendations are in assurance.json; use QGIS to locate each finding.',
           10, 240, 250, 12, 7, color=MUTED, page=1, max_lines=3)
    _section(layout, 'ASSESSMENT BOUNDARIES', 270, 137, 140, 1)
    _label(layout,
        'DRAFT_REVIEW_ONLY\n'
        'This package records the current engineering snapshot. A clean structural check is not approval to construct.\n\n'
        'Not assessed:\n'
        '- Power line crossing clearances\n'
        '- Optical loss and power budget\n'
        '- Common-risk route independence\n'
        '- Field conditions and local approvals\n\n'
        'Lengths are map geometry measurements in the stated metric CRS. Demand and prices remain unknown where source evidence is absent.',
        272, 147, 136, 105, 8, color=MUTED, page=1, max_lines=23)
    _label(layout, f'{number}  |  Revision {revision}  |  {date}  |  Status: {status}',
           10, 258, 400, 9, 8, True, page=1, max_lines=1)

    if not project.layoutManager().addLayout(layout):
        raise RuntimeError('DRAWING_LAYOUT_REGISTRATION_FAILED')
    files = {'pdf': 'review-drawing.pdf', 'png': 'review-drawing.png', 'qpt': 'review-drawing.qpt'}
    exporter = QgsLayoutExporter(layout)
    settings = QgsLayoutExporter.PdfExportSettings()
    settings.dpi = 200
    settings.textRenderFormat = Qgis.TextRenderFormat.AlwaysText
    settings.exportMetadata = True
    result = exporter.exportToPdf(str(output_directory / files['pdf']), settings)
    if result != QgsLayoutExporter.Success:
        raise RuntimeError(f'DRAWING_PDF_EXPORT_FAILED ({int(result)}): {exporter.errorFile()}')
    image = exporter.renderPageToImage(0, dpi=150)
    if image.isNull() or not image.save(str(output_directory / files['png']), 'PNG'):
        raise RuntimeError('DRAWING_PNG_EXPORT_FAILED: ' + str(output_directory / files['png']))
    context = QgsReadWriteContext()
    context.setPathResolver(QgsPathResolver(str(output_directory / 'Review.qgz')))
    if not layout.saveAsTemplate(str(output_directory / files['qpt']), context):
        raise RuntimeError('DRAWING_QPT_EXPORT_FAILED: ' + str(output_directory / files['qpt']))
    for filename in files.values():
        path = output_directory / filename
        if not path.is_file() or path.stat().st_size == 0:
            raise RuntimeError('DRAWING_EMPTY_OUTPUT: ' + str(path))
    return {**files, 'layout_name': name, 'page_count': 2, 'fingerprint': fingerprint,
            'map_crs': crs.authid(), 'map_scale': map_item.scale(),
            'paths': {key: str(output_directory / filename) for key, filename in files.items()}}


def _nice_interval(value):
    power = 10 ** math.floor(math.log10(max(value, .001)))
    return min((1, 2, 5, 10), key=lambda step: abs(step * power - value)) * power
