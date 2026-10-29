"""Recover annotation graphics without creating telecom assets or new CAD blocks."""
from shapely.geometry import GeometryCollection, Point, Polygon, mapping


def annotation_geometry(entity, fallback):
    from .source_geometry import decode_source_geometry
    kind = entity.dxftype()
    components, issues = [], []
    meta = dict(decoder='source_annotation_components_v1', components=components)
    if kind == 'DIMENSION':
        block = entity.get_geometry_block()
        meta.update(representation='NATIVE_DIMENSION_BLOCK_COMPONENTS',
                    source_block=entity.dxf.get('geometry'),
                    native_block_component_count=len(block) if block is not None else 0,
                    dimension_text_override=entity.dxf.get('text'),
                    actual_measurement=entity.dxf.get('actual_measurement'))
        if block is None or not len(block):
            return None, dict(meta, geometry_limitations=['DIMENSION_NATIVE_BLOCK_MISSING_OR_EMPTY'])
        children = list(entity.virtual_entities())
        if len(children) != len(block):
            issues.append('DIMENSION_NATIVE_BLOCK_COMPONENT_COPY_INCOMPLETE')
        origin = 'NATIVE_DIMENSION_BLOCK'
    else:
        # ezdxf uses retained proxy graphics when available, otherwise the
        # entity context. Preserve which representation was actually decoded.
        children = list(entity.virtual_entities())
        origin = 'MULTILEADER_PROXY_GRAPHICS' if entity.proxy_graphic else 'MULTILEADER_CONTEXT_RENDERER'
        meta.update(representation='MULTILEADER_GRAPHICS_AND_CONTEXT_TEXT', graphic_source=origin,
                    leader_paths=[[list(v) for v in line.vertices]
                                  for leader in entity.context.leaders for line in leader.lines])

    def visit(child, path, ancestry=()):
        child_kind = child.dxftype()
        if child_kind == 'INSERT':
            name = child.dxf.name
            if name in ancestry or len(ancestry) >= 32 or child.block() is None:
                issues.append('ANNOTATION_MISSING_OR_CYCLIC_INSERT:' + name)
                return
            skipped = []
            nested = list(child.virtual_entities(skipped_entity_callback=lambda e, reason: skipped.append(reason)))
            issues.extend('ANNOTATION_INSERT_COMPONENT_SKIPPED:' + str(reason) for reason in skipped)
            for i, part in enumerate(nested):
                visit(part, path + '/' + str(i), (*ancestry, name))
            return
        try:
            if child_kind in ('SOLID', 'TRACE'):
                # SOLID's DXF vertex order is not polygon order; ezdxf also
                # performs the source OCS->WCS conversion here.
                geometry = Polygon([(p.x, p.y) for p in child.wcs_vertices(close=True)])
                detail = {}
            else:
                geometry, detail = decode_source_geometry(child, fallback)
            if geometry is None or geometry.is_empty:
                raise ValueError('NO_COMPONENT_GEOMETRY')
            component = dict(component_id=path, type=child_kind, provenance=origin,
                             layer=child.dxf.get('layer', '0'), geometry=mapping(geometry))
            if child_kind in ('TEXT', 'MTEXT', 'ATTRIB', 'ATTDEF'):
                component['text'] = child.plain_text() if child_kind == 'MTEXT' else child.dxf.get('text', '')
                component['raw_text'] = child.text if child_kind == 'MTEXT' else child.dxf.get('text', '')
            if detail.get('geometry_limitations'):
                component['geometry_limitations'] = detail['geometry_limitations']
                issues.extend(detail['geometry_limitations'])
            components.append(component)
        except Exception as error:
            issues.append('ANNOTATION_COMPONENT_' + child_kind + ':' + str(error))

    for i, child in enumerate(children):
        visit(child, str(i))
    if kind != 'DIMENSION' and entity.context.mtext is not None:
        from ezdxf.tools.text import plain_mtext
        text = entity.context.mtext
        content = plain_mtext(text.default_content)
        # Proxy graphics often outline glyphs or omit MTEXT completely.
        # Keep searchable object-owned text, without guessing it from graphics.
        if content and not any(c.get('text') == content for c in components):
            components.append(dict(component_id='context-text', type='MTEXT', text=content,
                raw_text=text.default_content, provenance='MULTILEADER_CONTEXT_TEXT',
                geometry=mapping(Point(text.insert.x, text.insert.y))))
    if not components:
        issues.append('ANNOTATION_WITHOUT_RENDERABLE_COMPONENTS')
    if issues:
        meta['geometry_limitations'] = sorted(set(issues))
    from shapely.geometry import shape
    return GeometryCollection([shape(c['geometry']) for c in components]) if components else None, meta
