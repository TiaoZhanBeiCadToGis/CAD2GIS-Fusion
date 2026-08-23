from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Inches, Pt, RGBColor


ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "project" / "docs" / "competition" / "2026-08-21"
OUT.mkdir(parents=True, exist_ok=True)

SIMPLE_PATH = OUT / "智绘融通_作品介绍_简易版_V1.1_20260821.docx"
DETAIL_PATH = OUT / "智绘融通_作品介绍_详细版_V1.1_20260821.docx"

FONT_CN = "Microsoft YaHei"
FONT_BODY_CN = "SimSun"
NAVY = "17365D"
BLUE = "2E74B5"
LIGHT_BLUE = "EAF2F8"
PALE_BLUE = "F3F7FB"
GRAY = "667085"
LIGHT_GRAY = "F2F4F7"
MID_GRAY = "D0D5DD"
INK = "1F2937"
WHITE = "FFFFFF"
GREEN = "2E7D32"
ORANGE = "B54708"


def set_run_font(run, name=FONT_BODY_CN, size=11, bold=None, color=INK, italic=None):
    run.font.name = name
    run._element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), name)
    run._element.rPr.rFonts.set(qn("w:ascii"), "Calibri")
    run._element.rPr.rFonts.set(qn("w:hAnsi"), "Calibri")
    run.font.size = Pt(size)
    if bold is not None:
        run.bold = bold
    if italic is not None:
        run.italic = italic
    run.font.color.rgb = RGBColor.from_string(color)


def set_cell_shading(cell, fill):
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = tc_pr.find(qn("w:shd"))
    if shd is None:
        shd = OxmlElement("w:shd")
        tc_pr.append(shd)
    shd.set(qn("w:fill"), fill)


def set_cell_margins(cell, top=80, start=120, bottom=80, end=120):
    tc = cell._tc
    tc_pr = tc.get_or_add_tcPr()
    tc_mar = tc_pr.first_child_found_in("w:tcMar")
    if tc_mar is None:
        tc_mar = OxmlElement("w:tcMar")
        tc_pr.append(tc_mar)
    for tag, value in (("top", top), ("start", start), ("bottom", bottom), ("end", end)):
        node = tc_mar.find(qn(f"w:{tag}"))
        if node is None:
            node = OxmlElement(f"w:{tag}")
            tc_mar.append(node)
        node.set(qn("w:w"), str(value))
        node.set(qn("w:type"), "dxa")


def set_table_borders(table, color=MID_GRAY, size="6"):
    tbl_pr = table._tbl.tblPr
    borders = tbl_pr.find(qn("w:tblBorders"))
    if borders is None:
        borders = OxmlElement("w:tblBorders")
        tbl_pr.append(borders)
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        tag = borders.find(qn(f"w:{edge}"))
        if tag is None:
            tag = OxmlElement(f"w:{edge}")
            borders.append(tag)
        tag.set(qn("w:val"), "single")
        tag.set(qn("w:sz"), size)
        tag.set(qn("w:color"), color)


def set_cell_width(cell, width_twips):
    tc_pr = cell._tc.get_or_add_tcPr()
    tc_w = tc_pr.find(qn("w:tcW"))
    if tc_w is None:
        tc_w = OxmlElement("w:tcW")
        tc_pr.append(tc_w)
    tc_w.set(qn("w:w"), str(width_twips))
    tc_w.set(qn("w:type"), "dxa")


def set_repeat_table_header(row):
    tr_pr = row._tr.get_or_add_trPr()
    tbl_header = OxmlElement("w:tblHeader")
    tbl_header.set(qn("w:val"), "true")
    tr_pr.append(tbl_header)


def add_page_field(paragraph):
    paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    run = paragraph.add_run("第 ")
    set_run_font(run, name=FONT_CN, size=9, color=GRAY)
    fld = OxmlElement("w:fldSimple")
    fld.set(qn("w:instr"), "PAGE")
    paragraph._p.append(fld)
    run = paragraph.add_run(" 页")
    set_run_font(run, name=FONT_CN, size=9, color=GRAY)


def configure_styles(doc):
    section = doc.sections[0]
    section.page_width = Cm(21)
    section.page_height = Cm(29.7)
    section.top_margin = Cm(2.25)
    section.bottom_margin = Cm(2.25)
    section.left_margin = Cm(2.25)
    section.right_margin = Cm(2.25)
    section.header_distance = Cm(1.25)
    section.footer_distance = Cm(1.25)
    section.different_first_page_header_footer = True

    normal = doc.styles["Normal"]
    normal.font.name = FONT_BODY_CN
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), FONT_BODY_CN)
    normal._element.rPr.rFonts.set(qn("w:ascii"), "Calibri")
    normal._element.rPr.rFonts.set(qn("w:hAnsi"), "Calibri")
    normal.font.size = Pt(11)
    normal.font.color.rgb = RGBColor.from_string(INK)
    pf = normal.paragraph_format
    pf.space_before = Pt(0)
    pf.space_after = Pt(6)
    pf.line_spacing = 1.10

    for name, size, color, before, after in (
        ("Heading 1", 16, BLUE, 16, 8),
        ("Heading 2", 13, BLUE, 12, 6),
        ("Heading 3", 12, NAVY, 8, 4),
    ):
        style = doc.styles[name]
        style.font.name = FONT_CN
        style._element.rPr.rFonts.set(qn("w:eastAsia"), FONT_CN)
        style._element.rPr.rFonts.set(qn("w:ascii"), "Calibri")
        style._element.rPr.rFonts.set(qn("w:hAnsi"), "Calibri")
        style.font.size = Pt(size)
        style.font.bold = True
        style.font.color.rgb = RGBColor.from_string(color)
        style.paragraph_format.space_before = Pt(before)
        style.paragraph_format.space_after = Pt(after)
        style.paragraph_format.keep_with_next = True

    for style_name in ("List Bullet", "List Number"):
        style = doc.styles[style_name]
        style.font.name = FONT_BODY_CN
        style._element.rPr.rFonts.set(qn("w:eastAsia"), FONT_BODY_CN)
        style.font.size = Pt(11)
        style.paragraph_format.left_indent = Inches(0.5)
        style.paragraph_format.first_line_indent = Inches(-0.25)
        style.paragraph_format.space_after = Pt(8)
        style.paragraph_format.line_spacing = 1.167


def set_running_furniture(doc, short_title):
    section = doc.sections[0]
    doc.settings.odd_and_even_pages_header_footer = False
    add_page_field(section.footer.paragraphs[0])


def add_cover(doc, edition, audience, subtitle):
    for _ in range(4):
        p = doc.add_paragraph()
        p.paragraph_format.space_after = Pt(12)
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run("第十五届“挑战杯”中国大学生创业计划竞赛\n揭榜挂帅专项赛作品介绍")
    set_run_font(r, name=FONT_CN, size=12, bold=True, color=BLUE)
    p.paragraph_format.space_after = Pt(28)

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = Pt(10)
    r = p.add_run("智绘融通")
    set_run_font(r, name=FONT_CN, size=30, bold=True, color=NAVY)

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = Pt(8)
    r = p.add_run("面向通信基建的 CAD 到 GIS\n智能语义转换与轻量设计审查系统")
    set_run_font(r, name=FONT_CN, size=18, bold=True, color=BLUE)

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = Pt(30)
    r = p.add_run(subtitle)
    set_run_font(r, name=FONT_BODY_CN, size=11, color=GRAY)

    t = doc.add_table(rows=1, cols=1)
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    t.autofit = False
    cell = t.cell(0, 0)
    set_cell_width(cell, 7200)
    set_cell_shading(cell, LIGHT_BLUE)
    set_cell_margins(cell, top=180, bottom=180, start=240, end=240)
    set_table_borders(t, color=LIGHT_BLUE, size="2")
    p = cell.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = Pt(0)
    r = p.add_run("CAD 原图 → 标准 GIS → 候选设计 → 混合审查 → 数字化交付")
    set_run_font(r, name=FONT_CN, size=12, bold=True, color=NAVY)

    for _ in range(3):
        doc.add_paragraph()
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run(f"{edition}｜{audience}")
    set_run_font(r, name=FONT_CN, size=11, bold=True, color=GRAY)
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run("2026 年 8 月")
    set_run_font(r, name=FONT_CN, size=10.5, color=GRAY)
    doc.add_page_break()


def add_title(doc, text, subtitle=None):
    p = doc.add_paragraph(style="Heading 1")
    p.paragraph_format.space_before = Pt(0)
    r = p.add_run(text)
    set_run_font(r, name=FONT_CN, size=16, bold=True, color=BLUE)
    if subtitle:
        p = doc.add_paragraph()
        p.paragraph_format.space_after = Pt(12)
        r = p.add_run(subtitle)
        set_run_font(r, name=FONT_BODY_CN, size=10.5, italic=True, color=GRAY)


def add_heading(doc, text, level=2):
    p = doc.add_paragraph(style=f"Heading {level}")
    r = p.add_run(text)
    set_run_font(r, name=FONT_CN, size=13 if level == 2 else 12, bold=True, color=BLUE if level == 2 else NAVY)
    return p


def add_para(doc, text, bold_lead=None, align=None, color=INK, after=6):
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(after)
    if align is not None:
        p.alignment = align
    if bold_lead and text.startswith(bold_lead):
        r = p.add_run(bold_lead)
        set_run_font(r, name=FONT_CN, size=11, bold=True, color=color)
        r = p.add_run(text[len(bold_lead):])
        set_run_font(r, name=FONT_BODY_CN, size=11, color=color)
    else:
        r = p.add_run(text)
        set_run_font(r, name=FONT_BODY_CN, size=11, color=color)
    return p


def add_bullets(doc, items):
    for item in items:
        p = doc.add_paragraph(style="List Bullet")
        r = p.add_run(item)
        set_run_font(r, name=FONT_BODY_CN, size=11, color=INK)


def add_callout(doc, title, text, fill=PALE_BLUE, accent=NAVY):
    table = doc.add_table(rows=1, cols=1)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    cell = table.cell(0, 0)
    set_cell_width(cell, 9360)
    set_cell_shading(cell, fill)
    set_cell_margins(cell, top=160, bottom=160, start=200, end=200)
    set_table_borders(table, color=fill, size="2")
    p = cell.paragraphs[0]
    p.paragraph_format.space_after = Pt(4)
    r = p.add_run(title)
    set_run_font(r, name=FONT_CN, size=11.5, bold=True, color=accent)
    p = cell.add_paragraph()
    p.paragraph_format.space_after = Pt(0)
    r = p.add_run(text)
    set_run_font(r, name=FONT_BODY_CN, size=10.5, color=INK)
    doc.add_paragraph().paragraph_format.space_after = Pt(0)


def add_matrix(doc, headers, rows, widths=None):
    table = doc.add_table(rows=1, cols=len(headers))
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    set_table_borders(table)
    if widths is None:
        widths = [9360 // len(headers)] * len(headers)
    hdr = table.rows[0]
    set_repeat_table_header(hdr)
    for i, text in enumerate(headers):
        cell = hdr.cells[i]
        set_cell_width(cell, widths[i])
        set_cell_shading(cell, NAVY)
        set_cell_margins(cell)
        cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
        p = cell.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_after = Pt(0)
        r = p.add_run(text)
        set_run_font(r, name=FONT_CN, size=10.5, bold=True, color=WHITE)
    for row_idx, row in enumerate(rows):
        cells = table.add_row().cells
        for i, text in enumerate(row):
            set_cell_width(cells[i], widths[i])
            set_cell_margins(cells[i])
            if row_idx % 2 == 1:
                set_cell_shading(cells[i], PALE_BLUE)
            p = cells[i].paragraphs[0]
            p.paragraph_format.space_after = Pt(0)
            r = p.add_run(str(text))
            set_run_font(r, name=FONT_BODY_CN, size=9.8, color=INK)
    doc.add_paragraph().paragraph_format.space_after = Pt(0)
    return table


def add_flow(doc):
    labels = [
        ("01", "CAD 原始图纸", "统一外部入口"),
        ("02", "语义转换", "生成标准八图层"),
        ("03", "辅助设计", "生成或补全候选方案"),
        ("04", "混合审查", "规则判定 + 模型建议"),
        ("05", "数字交付", "QGIS 与结构化成果"),
    ]
    table = doc.add_table(rows=1, cols=5)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    for i, (num, title, desc) in enumerate(labels):
        cell = table.cell(0, i)
        set_cell_width(cell, 1872)
        set_cell_shading(cell, LIGHT_BLUE if i % 2 == 0 else PALE_BLUE)
        set_cell_margins(cell, top=180, bottom=180, start=90, end=90)
        p = cell.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_after = Pt(4)
        r = p.add_run(num)
        set_run_font(r, name=FONT_CN, size=9, bold=True, color=BLUE)
        p = cell.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_after = Pt(4)
        r = p.add_run(title)
        set_run_font(r, name=FONT_CN, size=10.3, bold=True, color=NAVY)
        p = cell.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_after = Pt(0)
        r = p.add_run(desc)
        set_run_font(r, name=FONT_BODY_CN, size=8.7, color=GRAY)
    set_table_borders(table, color=WHITE, size="12")
    doc.add_paragraph()


def new_doc(short_title):
    doc = Document()
    configure_styles(doc)
    set_running_furniture(doc, short_title)
    props = doc.core_properties
    props.title = short_title
    props.subject = "挑战杯作品介绍"
    props.author = "CAD2GIS 项目团队"
    props.keywords = "CAD, GIS, 通信基建, 智能转换, 辅助设计, 自动审查"
    return doc


def build_simple():
    doc = new_doc("智绘融通｜作品介绍（简易版）")
    add_cover(
        doc,
        "简易版",
        "面向组委会与首次了解项目的指导老师",
        "以一份 CAD 为入口，贯通数据转换、辅助设计、混合智能审查与成果交付。",
    )

    add_title(doc, "一、项目背景与行业痛点", "为什么通信工程需要从 CAD 图纸走向结构化 GIS 数据")
    add_para(doc, "通信基础设施设计长期以 CAD 图纸为主要载体。图纸适合绘制和展示，却不天然具备统一的业务语义、结构化属性和网络拓扑，难以直接进入 GIS 平台开展查询、统计、设计与质量审查。")
    add_matrix(doc, ["行业痛点", "具体表现", "带来的影响"], [
        ["数据难转换", "CAD 中大量对象以线、块、文字和图例表达", "依赖人工辨识、重画与录入"],
        ["语义难统一", "同类设施在不同图纸中名称、颜色和符号不一致", "成果质量受人员经验影响"],
        ["环节相互割裂", "转换、设计、审查分别使用不同数据和工具", "重复劳动，问题发现滞后"],
        ["结果难追溯", "自动处理若缺少证据记录，难以解释判断来源", "不利于工程复核与责任确认"],
    ], widths=[1800, 3780, 3780])
    add_callout(doc, "项目要解决的核心问题", "如何让一份通信工程 CAD 原图，在保留来源证据的前提下，自动转化为可计算、可设计、可审查和可交付的 GIS 数据。")
    doc.add_page_break()

    add_title(doc, "二、作品总体方案", "以 CAD 为统一入口，形成完整的数字化交付链路")
    add_flow(doc)
    add_para(doc, "作品以子赛题二的 CAD 到 GIS 智能转换为核心主线，在结构化八图层成果之上轻量融合子赛题一的智能辅助设计，以及子赛题三的混合智能审查。三个模块共享同一套数据，不要求用户为每个环节重复准备输入。")
    add_heading(doc, "统一八图层数据模型", 2)
    add_matrix(doc, ["设施与需求", "网络与承载", "服务区域"], [[
        "SITE、BOITE、PTECH、IMB",
        "CABLE、INFRASTRUCTURE",
        "ZPM、ZNRO",
    ]], widths=[3120, 3120, 3120])
    add_bullets(doc, [
        "源对象、转换对象和候选设计分别标记，自动结果不覆盖原图事实。",
        "无法从图纸或规范确认的标识、容量、坐标系和边界不自动编造。",
        "最终成果可在 QGIS 中查看、编辑、定位问题并继续工程处理。",
    ])
    doc.add_page_break()

    add_title(doc, "三、三项核心能力")
    add_heading(doc, "1. CAD 到 GIS 智能语义转换", 2)
    add_para(doc, "识别 CAD 主图、图例、表格和说明区域，解析图层、块、文字及空间关系，将具有工程含义的对象映射为标准八图层，并完成字段回填、拓扑检查和 GIS 成果输出。")
    add_heading(doc, "2. 轻量智能辅助设计", 2)
    add_para(doc, "判断项目处于勘察、部分设计或完整设计阶段，根据建筑需求、既有设施和经确认的设计参数，生成候选设施、服务关系和候选路由；对已有设计优先补全缺口，不无条件推翻重做。")
    add_heading(doc, "3. 规则与本地模型协同审查", 2)
    add_para(doc, "规则引擎检查文件、字段、几何、拓扑和容量等硬性问题；规划接入的本地领域模型负责语义风险识别、警告解释和整改建议。两类结果分开展示，最终由人工确认。")
    add_callout(doc, "为什么审查使用模型", "CAD 转换要求几何精确、结果可复现，因此依靠证据规则和空间算法；柔性审查涉及自然语言、语义矛盾和风险解释，更适合由本地模型辅助。模型不直接输出正式通过或失败。")
    doc.add_page_break()

    add_title(doc, "四、作品创新点")
    add_matrix(doc, ["创新点", "核心内容"], [
        ["从几何转换走向语义转换", "不仅搬运线条，还识别通信设施类型、属性、关系和来源证据。"],
        ["形成转换—设计—审查闭环", "同一份结构化数据贯通三个环节，减少重复准备和数据割裂。"],
        ["证据保留与人工确认", "记录 CAD 实体、文字和规则来源，使自动结果可解释、可追溯、可修订。"],
        ["配置化适配不同项目", "通过模板和规则配置适配不同国家、图纸习惯与交付要求。"],
        ["三级可信审查机制", "确定性规则负责硬性判定，本地领域模型负责柔性分析，人工负责最终确认。"],
    ], widths=[2500, 6860])
    add_para(doc, "项目当前已形成 CAD 到八图层 GIS 的主体代码、数据模型和样例成果，并已具备进一步接入候选设计和混合审查的工程基础。本地模型、规范检索和微调属于下一阶段规划，尚未计入当前完成度；现有测试记录也不等同于比赛准确率。", color=GRAY)
    doc.add_page_break()

    add_title(doc, "五、应用价值")
    add_matrix(doc, ["使用角色", "直接价值"], [
        ["通信设计人员", "减少对象重画、属性重复录入和基础网络连接操作。"],
        ["GIS 数据人员", "快速获得结构化、可查询、可编辑的标准 GIS 成果。"],
        ["质量审查人员", "批量发现常见问题，并定位到具体图层和空间对象。"],
        ["项目管理人员", "掌握转换、设计和审查过程，形成可追溯的质量记录。"],
        ["企业与行业", "沉淀可配置、可复用的通信工程数字化设计与交付能力。"],
    ], widths=[2200, 7160])
    add_heading(doc, "典型使用场景", 2)
    add_bullets(doc, [
        "历史通信 CAD 图纸批量入库和 GIS 化治理。",
        "勘察底图到候选设计方案的快速生成。",
        "设计成果提交前的完整性和拓扑预审。",
        "跨地区、跨模板工程数据的标准化交付。",
    ])
    doc.add_page_break()

    add_title(doc, "六、总结与作品愿景")
    add_callout(doc, "一句话总结", "智绘融通让通信工程 CAD 图纸从“只能看”转变为“可计算、可设计、可审查、可交付”的 GIS 数据资产。", fill=LIGHT_BLUE)
    add_para(doc, "作品坚持以真实 CAD 原图为入口，以标准八图层为数据底座，以候选设计和“规则引擎 + 本地模型 + 人工确认”的混合审查为能力延伸，最终形成通信基建设计与交付的轻量数智化闭环。")
    add_para(doc, "未来，项目将继续完善跨图纸语义适配、辅助设计质量、审查规则覆盖、本地模型与 QGIS 交互能力，并通过人工真值和可复现测试验证转换准确率、效率提升及风险识别能力。")
    add_heading(doc, "作品愿景", 2)
    add_para(doc, "成为连接 CAD 图纸、GIS 数据和通信工程业务规则的智能桥梁，让工程数据一次识别、持续复用，让设计过程更高效，让质量问题更早被发现，让数字化交付真正落到工程现场。")
    add_para(doc, "—— 智绘融通项目团队", align=WD_ALIGN_PARAGRAPH.RIGHT, color=GRAY, after=0)

    doc.save(SIMPLE_PATH)


def build_detail():
    doc = new_doc("智绘融通｜作品介绍（详细版）")
    add_cover(
        doc,
        "详细版",
        "面向指导老师、组委会评审与项目交流",
        "核心子赛题二，轻量融合辅助设计与本地模型增强审查，构建通信基建数智化闭环。",
    )

    add_title(doc, "内容提要")
    add_para(doc, "本说明从行业问题、总体方案、核心能力、技术选择、技术创新、赛题融合、当前进度、应用价值和后续计划等方面介绍“智绘融通”。重点说明作品为何以 CAD 原图为统一入口，以及规则引擎、本地领域模型和人工确认如何形成可信审查闭环。")
    add_matrix(doc, ["章节", "核心回答"], [
        ["项目背景", "为什么现有通信 CAD 交付方式需要数字化升级？"],
        ["总体方案", "一份 CAD 如何贯通转换、设计、审查和交付？"],
        ["核心能力", "系统当前解决哪些关键任务？"],
        ["创新与价值", "相较单纯格式转换，作品的差异在哪里？"],
        ["进度与计划", "现在已经做到什么，下一步如何完成？"],
    ], widths=[2300, 7060])
    add_callout(doc, "作品定位", "以子赛题二 CAD 到 GIS 迁移为核心成果，以轻量子赛题一和子赛题三强化作品的设计辅助与质量闭环。")
    doc.add_page_break()

    add_title(doc, "一、项目背景与行业痛点")
    add_para(doc, "通信基础设施规划、勘察、设计和施工交付中，大量工程信息仍以 CAD 图纸承载。CAD 擅长表达图形，却难以直接支撑 GIS 查询、网络拓扑分析、资源统计和自动审查。传统转换往往依赖人工重画和属性录入，成本高、周期长，而且容易丢失图纸中的业务含义。")
    add_matrix(doc, ["问题", "现状", "后果"], [
        ["图形与业务脱节", "线、块和文字缺少统一语义", "导入 GIS 后仍需大量人工整理"],
        ["标准不统一", "不同项目的图层、符号和命名习惯不同", "规则难复用，质量依赖个人经验"],
        ["拓扑关系隐含", "连接关系常通过靠近、相交或示意图表达", "网络分析和资源核算困难"],
        ["设计环节重复", "GIS 化后仍需重新绘制部分设施和路线", "数据无法在流程中持续复用"],
        ["审查发现较晚", "大量检查在交付前由人工集中完成", "修改成本高，问题难定位"],
    ], widths=[1900, 3730, 3730])
    add_callout(doc, "核心需求", "将 CAD 中分散的图形、文字和工程关系转化为结构化 GIS 数据，并让这份数据继续服务于辅助设计、自动审查和成果交付。")
    doc.add_page_break()

    add_title(doc, "二、作品总体方案")
    add_flow(doc)
    add_heading(doc, "1. 统一入口", 2)
    add_para(doc, "用户从 CAD 原始图纸开始，不需要为子赛题一和子赛题三另外准备一套外部输入模板。系统首先完成子赛题二转换，再将内部八图层成果传递给后续模块。")
    add_heading(doc, "2. 统一数据底座", 2)
    add_matrix(doc, ["标准图层", "主要表达内容"], [
        ["SITE", "站点、机房、汇聚或配线节点"],
        ["BOITE / PTECH", "接续分纤设施以及杆、井等技术点"],
        ["IMB", "建筑、用户或需求单元"],
        ["CABLE / INFRASTRUCTURE", "通信线缆和管道、杆路、沟槽等承载设施"],
        ["ZPM / ZNRO", "配线区域和汇聚覆盖区域"],
    ], widths=[2800, 6560])
    add_heading(doc, "3. 统一状态与证据", 2)
    add_para(doc, "系统区分源对象、转换对象、候选对象、修改对象和人工确认对象。所有自动生成结果保留来源实体、判断规则和处理状态，候选设计不会覆盖原始事实。")
    doc.add_page_break()

    add_title(doc, "三、核心能力一：CAD 到 GIS 智能语义转换")
    add_para(doc, "该能力是作品主线，对应子赛题二。系统目标不是简单完成文件格式变化，而是把 CAD 中的通信设施及其关系转化为可计算的 GIS 业务对象。")
    add_matrix(doc, ["处理环节", "主要任务"], [
        ["图纸解析", "读取图层、块、属性、文字、线型和几何对象"],
        ["区域分区", "区分物理主图、光纤示意、图例、表格、标题栏和图框"],
        ["语义映射", "将有效对象映射至八类业务图层"],
        ["证据回填", "依据块属性、对象文字、图层和图例等证据填写字段"],
        ["拓扑处理", "检查和处理可确定的断裂、悬挂、孤立及连接偏移"],
        ["标准输出", "生成 GIS 文件、QGIS 工程、样式和质量报告"],
    ], widths=[2200, 7160])
    add_heading(doc, "可信处理原则", 2)
    add_bullets(doc, [
        "图例、材料表和示意图可以提供证据，但不直接生成物理业务几何。",
        "标识、容量、线缆角色、CRS 和区域边界缺少可靠证据时保持为空或待确认。",
        "修复后的交付几何与源 CAD 证据同时保留，便于追溯。",
        "自动通过不等同于人工确认准确，正式准确率必须依靠冻结真值集测算。",
    ])
    doc.add_page_break()

    add_title(doc, "四、核心能力二：轻量智能辅助设计")
    add_para(doc, "该能力对应子赛题一的轻量融合。模块读取转换后的八图层成果，先判断设计阶段，再决定生成完整候选、补全缺失部分，还是仅给出局部优化建议。")
    add_matrix(doc, ["输入状态", "系统策略", "输出"], [
        ["勘察底图", "提取需求并生成设施、服务关系和路由候选", "完整候选草案"],
        ["部分设计", "保护已有对象，识别未覆盖需求和拓扑缺口", "增量补全候选"],
        ["完整设计", "不全量重设计，只识别局部缺口或优化点", "局部建议并转入审查"],
    ], widths=[2000, 4560, 2800])
    add_heading(doc, "候选路由优先级", 2)
    add_bullets(doc, [
        "优先复用已有 INFRASTRUCTURE 网络。",
        "其次使用用户指定的设计走廊。",
        "再次使用可选的本地道路矢量网络。",
        "缺少网络时才使用几何直连兜底，并明确标为待人工复核。",
    ])
    add_callout(doc, "设计边界", "设备容量、距离阈值、正式编号和服务区边界必须来自赛方规范、项目配置或人工确认，不能根据单个样例硬编码。")
    doc.add_page_break()

    add_title(doc, "五、核心能力三：混合智能审查")
    add_para(doc, "该能力对应子赛题三的轻量融合，规划采用“确定性规则引擎 + 本地领域模型 + 人工确认”。正式通过或失败由规则和数据证据产生；本地模型负责柔性语义分析，并与硬性结论分开展示。")
    add_matrix(doc, ["审查层", "主要职责", "允许输出"], [
        ["确定性规则", "文件、字段、几何、拓扑、覆盖和容量等硬性检查", "PASS / FAIL / UNVERIFIABLE"],
        ["本地领域模型", "语义风险、警告解释、问题归纳和整改建议", "INFO / WARNING / SUGGESTION"],
        ["人工复核", "确认规则适用性，接受、修改或否决模型建议", "最终确认结果"],
    ], widths=[2100, 5000, 2260])
    add_heading(doc, "规则审查范围", 2)
    add_matrix(doc, ["规则类别", "典型检查内容"], [
        ["完整性", "文件、图层、字段、必填值、坐标系和附件是否齐全"],
        ["几何与拓扑", "空几何、无效几何、重复、孤立、悬挂、断裂和越界"],
        ["资源与设计", "需求覆盖、设施连接、候选路由复核和容量约束"],
        ["交付文档", "照片、材料、清单、编号与空间对象是否能够关联"],
    ], widths=[2200, 7160])
    doc.add_page_break()

    add_title(doc, "六、为什么转换不用 LLM，柔性审查使用本地模型")
    add_matrix(doc, ["处理环节", "任务特点", "技术选择"], [
        ["CAD 到 GIS 转换", "几何、坐标、标识和拓扑要求精确、可复现", "证据规则与空间算法"],
        ["硬性设计审查", "有明确字段、距离、容量和连接标准", "确定性规则引擎"],
        ["柔性设计审查", "涉及自然语言、语义矛盾、风险解释和建议", "本地领域模型"],
        ["最终工程结论", "涉及专业判断和工程责任", "人工确认"],
    ], widths=[2200, 4600, 2560])
    add_heading(doc, "本地模型的嵌入方式", 2)
    add_bullets(doc, [
        "模型不直接读取完整 CAD 或 GeoPackage，而是读取包含对象、规则、来源和规范片段的审查证据包。",
        "设计规范通过本地 RAG 检索提供依据，规范更新时不依赖重新训练模型。",
        "模型输出使用固定 JSON，并校验证据引用；证据不足时必须建议人工复核。",
        "后续在积累人工确认样本后，再使用 LoRA 等方式优化术语理解、警告分类和结构化输出。",
        "模型不可用时，规则引擎和基础报告仍可独立运行。",
    ])
    add_callout(doc, "当前状态边界", "本地模型、规范检索和领域微调是下一阶段拟实现能力，目前尚未计入项目完成度，也不作为已经取得的比赛指标。")
    add_para(doc, "赛方提供的 PushPK 是一套 QGIS 施工项目数据库，可作为另一类真实工程数据的辅助适配样例；它不是一张 CAD 图，也不是项目主入口。", color=GRAY)
    doc.add_page_break()

    add_title(doc, "七、作品创新点")
    add_matrix(doc, ["创新方向", "作品做法", "带来的价值"], [
        ["语义化转换", "融合图形、文字、图层、块属性和图例证据", "从“搬运线条”升级为“理解工程对象”"],
        ["连续业务闭环", "八图层同时服务设计和审查", "减少重复输入和数据割裂"],
        ["证据可追溯", "保存原对象、来源文本、规则和置信信息", "便于人工复核和持续改进"],
        ["候选而非替代", "自动结果与源数据分离并经过人工确认", "兼顾效率、工程责任和安全"],
        ["三级可信审查", "规则硬判定、本地模型柔性分析、人工最终确认", "兼顾智能性、可复现性和工程责任"],
        ["本地模型与规范检索", "模型本地部署，规范通过 RAG 提供动态依据", "降低数据外发和标准过期风险"],
        ["配置化适配", "使用不同 profile 管理项目和模板差异", "支持跨地区、跨工程扩展"],
    ], widths=[1900, 4200, 3260])
    doc.add_page_break()

    add_title(doc, "八、当前成果与赛题对应")
    add_heading(doc, "当前项目基础", 2)
    add_bullets(doc, [
        "已形成 CAD 到八图层 GIS 的主体代码结构、规则配置和输出体系。",
        "已开展摩洛哥和印度尼西亚样例处理，并形成规范化成果目录。",
        "已具备字段处理、拓扑检查、GIS 写出和 FastAPI 等基础能力。",
        "最近一次项目交接记录为 482 项测试通过、63 项警告；这反映软件测试状态，不代表比赛准确率。",
        "已完成子赛题一成对样例、子赛题三设计规范和 PushPK 工程包的初步分析。",
        "本地模型、规范检索和微调模块尚待实现，当前只完成技术路线设计。",
    ])
    add_matrix(doc, ["子赛题", "作品功能", "当前定位", "指标方向"], [
        ["子赛题二", "CAD 解析、语义转换、八图层输出", "核心主线", "迁移准确率目标不低于 90%"],
        ["子赛题一", "候选设施、服务关系和路由生成", "轻量融合", "效率提升 30% 或操作减少 50%"],
        ["子赛题三", "规则硬审查、本地模型柔性分析和人工复核", "轻量融合", "覆盖率 80%、关键风险准确率 95%"],
    ], widths=[1500, 3600, 1700, 2560])
    add_para(doc, "以上比赛指标均为目标值。项目将在人工真值集、人工设计基线和人工审查标注冻结后进行正式测算，未测试前不宣称已经达标。", color=ORANGE)
    doc.add_page_break()

    add_title(doc, "九、应用价值")
    add_matrix(doc, ["对象", "应用价值"], [
        ["设计人员", "降低对象重画、属性录入和基础连接工作量，把时间集中在专业判断。"],
        ["GIS 人员", "快速获得结构化、可查询、可编辑和可统计的标准成果。"],
        ["审查人员", "批量执行重复检查，直接定位问题对象、规则依据和整改方向。"],
        ["项目管理者", "掌握各阶段数据状态、异常和人工确认记录，提升交付可追溯性。"],
        ["企业", "沉淀通信工程图纸理解、数据转换和质量规则资产。"],
        ["行业", "为历史图纸治理、数字孪生底座和智能设计交付提供标准化入口。"],
    ], widths=[2100, 7260])
    add_heading(doc, "可落地场景", 2)
    add_bullets(doc, [
        "历史 CAD 图纸批量 GIS 化与资源入库。",
        "勘察数据快速形成候选网络设计。",
        "工程设计提交前的自动预审和问题整改。",
        "多地区、多模板成果的统一转换和质量治理。",
    ])
    doc.add_page_break()

    add_title(doc, "十、后续实施计划")
    add_matrix(doc, ["阶段", "重点工作", "建议工期", "主要成果"], [
        ["主链冻结", "固定样例、全量回归、冻结真值和演示命令", "3—5 天", "稳定八图层成果与准确率报告"],
        ["轻量设计", "阶段识别、需求聚合、候选设施和路由", "7—10 天", "候选设计 GeoPackage 与指标记录"],
        ["规则审查", "规则台账、规则引擎、问题定位和基础报告", "7—10 天", "硬性审查 JSON/GPKG/HTML"],
        ["模型增强", "本地模型、规范检索、结构化建议和安全降级", "6—9 天", "柔性建议与增强报告"],
        ["领域微调", "人工反馈集、LoRA 微调和对照实验", "4—7 天", "微调模型与模型指标报告"],
        ["融合验证", "统一流程、QGIS 展示、人工基线和演示材料", "3—5 天", "可运行程序、验证报告与演示视频"],
    ], widths=[1700, 3800, 1500, 2360])
    add_callout(doc, "工期判断", "规则审查加本地模型报告助手可在约 2 周形成轻量演示；不含微调的完整融合约需 3—4 周；加入有效数据整理、微调和对照实验后约需 4—5 周。")
    add_heading(doc, "关键风险控制", 2)
    add_bullets(doc, [
        "冻结代表性真值集，避免用软件测试数量替代业务准确率。",
        "所有容量、坐标系、正式编号和区域边界均需可靠来源。",
        "候选设计与原始数据分离，保留人工确认和否决机制。",
        "优先实现依据明确、可构造正反样例的审查规则。",
        "模型只能输出柔性建议，证据不足时拒绝判断；模型不可用时自动降级。",
    ])
    doc.add_page_break()

    add_title(doc, "十一、总结与作品愿景")
    add_callout(doc, "作品核心表述", "本作品以 CAD 原图为入口，将非结构化工程图纸转化为标准八图层 GIS 数据；在此基础上生成可解释、可确认的候选设计，并采用“确定性规则引擎 + 本地领域模型 + 人工确认”的混合智能审查机制，形成“转换—设计—审查—交付”的通信基建数智化闭环。")
    add_heading(doc, "作品愿景", 2)
    add_para(doc, "智绘融通希望成为连接 CAD 图纸、GIS 数据与通信工程规则的智能桥梁：让工程数据一次识别、持续复用，让设计人员减少重复操作，让审查人员更早发现风险，让项目成果以可计算、可追溯的方式交付。")
    add_heading(doc, "近期目标", 2)
    add_bullets(doc, [
        "完成一份 CAD 到八图层、候选设计、规则审查、本地模型建议和 QGIS 展示的端到端演示。",
        "建立可复现的人工真值、设计基线和审查标注体系。",
        "以真实测试验证迁移准确率、效率提升、审查覆盖率和关键风险识别准确率。",
    ])
    add_para(doc, "注：本文依据比赛方案、赛方样例、赛题三设计规范及 CAD2GIS 项目截至 2026-08-21 的开发记录整理。", color=GRAY, after=0)

    doc.save(DETAIL_PATH)


if __name__ == "__main__":
    build_simple()
    build_detail()
    print("Generated 2 DOCX files in project/docs/competition/2026-08-21")
