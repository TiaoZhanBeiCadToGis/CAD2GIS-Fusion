"""Layer-scoped editing symbols: selected polygons never cover the imagery."""
from qgis.core import Qgis,QgsFillSymbol,QgsLineSymbol


def apply_manual_edit_style(layer,color):
    if layer.geometryType()==Qgis.GeometryType.Polygon:
        normal=QgsFillSymbol.createSimple({'style':'no','outline_style':'solid',
            'outline_color':color,'outline_width':'.3'})
        selected=QgsFillSymbol.createSimple({'style':'no','outline_style':'solid',
            'outline_color':'0,235,255,255','outline_width':'.75'})
    elif layer.geometryType()==Qgis.GeometryType.Line:
        normal=QgsLineSymbol.createSimple({'line_color':color,'line_width':'.55'})
        selected=QgsLineSymbol.createSimple({'line_color':'0,235,255,255','line_width':'.9'})
    else:
        raise ValueError('MANUAL_EDIT_STYLE_REQUIRES_POLYGON_OR_LINE')
    layer.renderer().setSymbol(normal)
    selection=layer.selectionProperties()
    selection.setSelectionSymbol(selected)
    selection.setSelectionRenderingMode(Qgis.SelectionRenderingMode.CustomSymbol)
    layer.triggerRepaint()
