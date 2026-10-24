"""Read-only CAD intake inventory, shared by conversion, HTTP, QGIS and MCP.

Counts describe stored entities, not exploded instances or business recall.
Only referenced block definitions are visited. Dependencies are recorded, never
opened: their filenames are untrusted drawing content, not filesystem authority.
"""
from collections import Counter, deque


SCHEMA_VERSION = 'fiberweave-source-audit-1'
_TEXT = {'TEXT', 'MTEXT', 'ATTRIB', 'ATTDEF', 'DIMENSION', 'MULTILEADER'}
_VISUAL = {'IMAGE', 'PDFUNDERLAY', 'DGNUNDERLAY', 'DWFUNDERLAY'}
_UNITS = {0: 'unspecified', 1: 'inch', 2: 'foot', 4: 'millimetre',
          5: 'centimetre', 6: 'metre', 7: 'kilometre', 21: 'US survey foot'}


def audit_summary(audit):
    """Keep the public conversion manifest compact; intake retains full samples."""
    if not audit:
        return None
    return {key: audit[key] for key in ('schema_version', 'status', 'summary_text',
            'engineering_approval', 'absolute_accuracy_verified', 'units')} | {
        'warnings': [{key: row[key] for key in ('code', 'count', 'message', 'required_action')}
                     for row in audit['warnings']],
        'entity_count': audit['inventory']['entity_count'],
        'annotation_count': audit['annotations']['count'],
        'external_geometry_count': audit['dependencies']['count'],
        'detail_location': 'source intake inspection and pipeline stats.source_audit',
    }


def audit_document(doc, detection=None):
    """Bound samples while retaining complete counters; never infer a CRS."""
    detection = detection or {}
    counts = {scope: Counter() for scope in ('modelspace', 'paperspace', 'referenced_blocks')}
    layers, styles = Counter(), Counter()
    text_samples, risks = [], {}
    pending, visited = deque(), set()

    def risk(code, entity, scope, detail, action):
        item = risks.setdefault(code, dict(code=code, count=0, samples=[],
                                           message=detail, required_action=action))
        item['count'] += 1
        if len(item['samples']) < 20:
            item['samples'].append(dict(handle=entity.dxf.get('handle', ''), scope=scope,
                                         entity_type=entity.dxftype(), layer=entity.dxf.get('layer', '')))

    def visit(entity, scope):
        kind = entity.dxftype()
        counts[scope][kind] += 1
        layers[str(entity.dxf.get('layer', '0'))] += 1
        if kind == 'INSERT':
            pending.append(str(entity.dxf.name))
            for attrib in entity.attribs:
                visit(attrib, scope)
        if kind in _TEXT:
            if kind in {'TEXT', 'MTEXT', 'ATTRIB', 'ATTDEF'}:
                styles[str(entity.dxf.get('style', 'Standard'))] += 1
            if len(text_samples) < 20 and kind in {'TEXT', 'MTEXT', 'ATTRIB', 'ATTDEF'}:
                text = entity.plain_text() if kind == 'MTEXT' else str(entity.dxf.get('text', ''))
                text_samples.append(dict(handle=entity.dxf.get('handle', ''), scope=scope,
                                         layer=entity.dxf.get('layer', ''), text=text[:240],
                                         text_truncated=len(text) > 240))
        if kind == 'ACAD_PROXY_ENTITY':
            risk('PROXY_ENTITY', entity, scope, '存在代理实体，通用 DXF 解析不能证明其完整保留。',
                 '核对源 CAD 画面及对象清单，必要时由原软件导出普通实体。')
        elif kind == 'OLE2FRAME':
            risk('OLE_CONTENT', entity, scope, '存在 OLE 内容，其表格或图像内容不能仅靠几何转换核验。',
                 '补充可读表格或原始附件；OCR 只能生成待复核候选。')
        elif kind in _VISUAL:
            risk('VISUAL_REFERENCE', entity, scope, '存在图像或底图参照，尚未验证外部资源。',
                 '核对参照文件及其配准；不把底图视觉重合作为测量精度。')

    for layout in doc.layouts:
        scope = 'modelspace' if layout.name == 'Model' else 'paperspace'
        for entity in layout:
            visit(entity, scope)
    dependencies = []
    dependency_count = 0
    missing_blocks = []
    missing_block_count = 0
    while pending:
        name = pending.popleft()
        key = name.casefold()
        if key in visited:
            continue
        visited.add(key)
        if name not in doc.blocks:
            missing_block_count += 1
            if len(missing_blocks) < 20:
                missing_blocks.append(name)
            continue
        block = doc.blocks[name]
        flags = int(block.block.dxf.get('flags', 0))
        if flags & (4 | 8):
            dependency_count += 1
            if len(dependencies) < 20:
                dependencies.append(dict(block=name, handle=block.block.dxf.get('handle', ''),
                    path=str(block.block.dxf.get('xref_path', ''))[:512],
                    status='NOT_MATERIALIZED_OR_VERIFIED', embedded_entity_count=len(block)))
        for entity in block:
            visit(entity, 'referenced_blocks')

    warnings = list(risks.values())
    def warn(code, message, action, count=1):
        warnings.append(dict(code=code, count=count, message=message, required_action=action))
    if dependency_count:
        warn('EXTERNAL_GEOMETRY', '引用了外部 CAD 块；当前文件不能证明外部几何齐全。',
             '由原 CAD 软件绑定外参后重新检查，或提供独立核验的完整源包。', dependency_count)
    if missing_block_count:
        warn('MISSING_BLOCK', '有 INSERT 引用不存在的块定义。', '修复块定义并重新导出源文件。', missing_block_count)
    embedded = detection.get('embedded_geodata') or {}
    if not embedded.get('epsg'):
        warn('CRS_UNDECLARED', '图纸没有可读取的明确 EPSG 声明。',
             '提供经审核的源 CRS 或控制点；量级候选不能自动写入 EPSG。')
    units = int(doc.header.get('$INSUNITS', 0))
    if units != 6:
        warn('UNITS_REQUIRE_REVIEW', '绘图单位未声明为米；插入单位不等于测量单位证明。',
             '核对绘图单位、源 CRS 单位与工程容差；不自动缩放。')
    total = sum(sum(c.values()) for c in counts.values())
    annotation_count = sum(sum(n for k, n in c.items() if k in _TEXT) for c in counts.values())
    style_records = []
    for style in doc.styles:
        if style.dxf.name in styles and len(style_records) < 20:
            style_records.append(dict(name=style.dxf.name, font=style.dxf.get('font', ''),
                                      bigfont=style.dxf.get('bigfont', ''), availability='NOT_CHECKED'))
    return dict(schema_version=SCHEMA_VERSION, status='REVIEW_REQUIRED' if warnings else 'INVENTORIED',
        trust='source_content', engineering_approval=False, absolute_accuracy_verified=False,
        inventory=dict(counting_basis='stored layout entities + unique referenced block definitions + attached attributes; not exploded instances',
            entity_count=total, by_space={k: dict(sorted(v.items())) for k, v in counts.items()},
            layer_count=len(layers), layers=[dict(name=k, count=v) for k, v in layers.most_common(30)],
            layer_preview_truncated=len(layers) > 30, referenced_block_count=len(visited)),
        units=dict(insunits=units, declared_name=_UNITS.get(units, 'other'), automatic_scaling=False),
        dependencies=dict(count=dependency_count, items=dependencies, truncated=dependency_count > len(dependencies),
                          policy='record_only_no_external_file_access', missing_block_count=missing_block_count,
                          missing_block_samples=missing_blocks),
        annotations=dict(count=annotation_count, samples=text_samples, styles=style_records,
                         sample_truncated=annotation_count > len(text_samples),
                         policy='CAD text is evidence; GIS labels must reference business fields'),
        warnings=warnings,
        summary_text=f'源检查：{total} 条存储实体，{annotation_count} 条文字/标注，{dependency_count} 个外参，{len(warnings)} 类待核对项。')
