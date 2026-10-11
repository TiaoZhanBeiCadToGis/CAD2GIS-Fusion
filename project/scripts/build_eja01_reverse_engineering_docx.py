"""Create the developer-facing EJA01 reverse-engineering guide."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK, WD_LINE_SPACING
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor


BLUE = "1F4E78"
LIGHT_BLUE = "DDEBF7"
BLACK = "111827"
GRAY = "667085"
WHITE = "FFFFFF"
FONT_CN = "Microsoft YaHei"


def set_cell_shading(cell, fill: str) -> None:
    properties = cell._tc.get_or_add_tcPr()
    shading = properties.find(qn("w:shd"))
    if shading is None:
        shading = OxmlElement("w:shd")
        properties.append(shading)
    shading.set(qn("w:fill"), fill)


def set_repeat_table_header(row) -> None:
    properties = row._tr.get_or_add_trPr()
    repeat = OxmlElement("w:tblHeader")
    repeat.set(qn("w:val"), "true")
    properties.append(repeat)


def set_cell_margins(cell, top=80, start=90, bottom=80, end=90) -> None:
    tc = cell._tc
    tc_pr = tc.get_or_add_tcPr()
    tc_mar = tc_pr.first_child_found_in("w:tcMar")
    if tc_mar is None:
        tc_mar = OxmlElement("w:tcMar")
        tc_pr.append(tc_mar)
    for margin, value in (("top", top), ("start", start), ("bottom", bottom), ("end", end)):
        node = tc_mar.find(qn(f"w:{margin}"))
        if node is None:
            node = OxmlElement(f"w:{margin}")
            tc_mar.append(node)
        node.set(qn("w:w"), str(value))
        node.set(qn("w:type"), "dxa")


def set_cell_width(cell, width_cm: float) -> None:
    cell.width = Cm(width_cm)
    properties = cell._tc.get_or_add_tcPr()
    tc_width = properties.find(qn("w:tcW"))
    if tc_width is None:
        tc_width = OxmlElement("w:tcW")
        properties.append(tc_width)
    tc_width.set(qn("w:w"), str(int(width_cm * 567)))
    tc_width.set(qn("w:type"), "dxa")


def set_run_font(run, size: float = 10.5, bold: bool = False, color: str = BLACK) -> None:
    run.font.name = FONT_CN
    run._element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), FONT_CN)
    run._element.get_or_add_rPr().rFonts.set(qn("w:ascii"), "Arial")
    run._element.get_or_add_rPr().rFonts.set(qn("w:hAnsi"), "Arial")
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = RGBColor.from_string(color)


def add_page_number(paragraph) -> None:
    paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    run = paragraph.add_run("第 ")
    set_run_font(run, 8.5, color=GRAY)
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = " PAGE "
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    run._r.extend([begin, instr, end])
    tail = paragraph.add_run(" 页")
    set_run_font(tail, 8.5, color=GRAY)


def add_paragraph(document, text: str, *, bold_lead: str | None = None, style=None):
    paragraph = document.add_paragraph(style=style)
    paragraph.paragraph_format.space_after = Pt(5)
    paragraph.paragraph_format.line_spacing_rule = WD_LINE_SPACING.SINGLE
    paragraph.paragraph_format.line_spacing = 1.25
    if bold_lead and text.startswith(bold_lead):
        lead = paragraph.add_run(bold_lead)
        set_run_font(lead, bold=True)
        body = paragraph.add_run(text[len(bold_lead) :])
        set_run_font(body)
    else:
        run = paragraph.add_run(text)
        set_run_font(run)
    return paragraph


def add_bullet(document, text: str) -> None:
    paragraph = add_paragraph(document, text, style="List Bullet")
    paragraph.paragraph_format.left_indent = Cm(0.6)
    paragraph.paragraph_format.first_line_indent = Cm(-0.3)


def add_heading(document, text: str, level: int = 1) -> None:
    paragraph = document.add_paragraph()
    paragraph.style = document.styles[f"Heading {level}"]
    paragraph.paragraph_format.keep_with_next = True
    paragraph.paragraph_format.space_before = Pt(12 if level == 1 else 8)
    paragraph.paragraph_format.space_after = Pt(5)
    run = paragraph.add_run(text)
    set_run_font(run, 14 if level == 1 else 11.5, bold=True, color=BLUE)


def add_caption(document, text: str) -> None:
    paragraph = document.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    paragraph.paragraph_format.space_before = Pt(2)
    paragraph.paragraph_format.space_after = Pt(8)
    run = paragraph.add_run(text)
    set_run_font(run, 8.5, color=GRAY)


def add_table(document, headers: list[str], rows: list[list[object]], widths=None):
    table = document.add_table(rows=1, cols=len(headers))
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.style = "Table Grid"
    table.autofit = False
    header = table.rows[0]
    set_repeat_table_header(header)
    for index, value in enumerate(headers):
        cell = header.cells[index]
        cell.text = str(value)
        cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
        set_cell_shading(cell, BLUE)
        set_cell_margins(cell)
        if widths:
            set_cell_width(cell, widths[index])
        for paragraph in cell.paragraphs:
            paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
            paragraph.paragraph_format.keep_with_next = True
            for run in paragraph.runs:
                set_run_font(run, 8.5, bold=True, color=WHITE)
    for row_index, values in enumerate(rows):
        cells = table.add_row().cells
        for index, value in enumerate(values):
            cell = cells[index]
            cell.text = "" if value is None else str(value)
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            set_cell_margins(cell)
            if row_index % 2 == 0:
                set_cell_shading(cell, "F7FAFC")
            for paragraph in cell.paragraphs:
                paragraph.paragraph_format.space_after = Pt(0)
                paragraph.paragraph_format.line_spacing = 1.05
                for run in paragraph.runs:
                    set_run_font(run, 8.2)
        if widths:
            for index, width in enumerate(widths):
                set_cell_width(cells[index], width)
    return table


def create_document(baseline: dict, scenarios: list[dict], output_path: Path) -> None:
    document = Document()
    section = document.sections[0]
    section.page_width = Cm(21)
    section.page_height = Cm(29.7)
    section.top_margin = Cm(1.8)
    section.bottom_margin = Cm(1.7)
    section.left_margin = Cm(1.9)
    section.right_margin = Cm(1.9)

    normal = document.styles["Normal"]
    normal.font.name = FONT_CN
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), FONT_CN)
    normal.font.size = Pt(10.5)
    for style_name in ("Heading 1", "Heading 2", "Heading 3"):
        style = document.styles[style_name]
        style.font.name = FONT_CN
        style._element.rPr.rFonts.set(qn("w:eastAsia"), FONT_CN)

    header = section.header.paragraphs[0]
    header.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    run = header.add_run("EJA01｜证据驱动的光纤入户辅助设计")
    set_run_font(run, 8.5, bold=True, color=GRAY)
    add_page_number(section.footer.paragraphs[0])

    title = document.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title.paragraph_format.space_before = Pt(55)
    title.paragraph_format.space_after = Pt(15)
    run = title.add_run("EJA01 光纤入户设计逻辑逆向说明")
    set_run_font(run, 24, bold=True, color=BLACK)
    subtitle = document.add_paragraph()
    subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = subtitle.add_run("从场勘、完整设计到机架／束管／纤芯／熔接证据链")
    set_run_font(run, 13, color=BLUE)
    meta = document.add_paragraph()
    meta.alignment = WD_ALIGN_PARAGRAPH.CENTER
    meta.paragraph_format.space_before = Pt(26)
    run = meta.add_run("开发基线 · 逆向学习 · 智能审查\n2026-10-11")
    set_run_font(run, 10, color=GRAY)
    document.add_page_break()

    add_heading(document, "1. 结论与适用边界")
    add_paragraph(
        document,
        "核心结论：EJA01 不是“单张 CAD 转八图层”的样例，而是一组可相互校验的工程证据。场勘侧提供建筑位置与需求；完整设计补充 PM、服务区、盒、光缆、技术点和基础设施；光纤交付表再补充机架、托盘、束管、纤芯及盒内状态。开发时必须把空间对象与光纤逻辑分层保存，再用显式关系连接。",
        bold_lead="核心结论：",
    )
    add_paragraph(
        document,
        "本说明是基于现有文件的逆向工程结果，不替代运营商正式设计规范。凡是能从文件直接读取的内容标为 SOURCE_FACT；可复算的关系标为 DETERMINISTIC_DERIVATION；业务约束标为 REVIEWED_RULE；无法由现有文件确定的含义必须保留为 HYPOTHESIS、CONFLICT 或 UNRESOLVED。",
    )
    controls = baseline["control_totals"]
    add_table(
        document,
        ["阶段", "空间对象", "需求控制数", "可回答的问题"],
        [
            ["场勘", "SITE 1；IMB 51", "住宅 982；商用 36；合计 1018", "在哪里、有什么建筑、需要多少户"],
            ["完整设计", "SITE 3；BOITE 118；PTECH 141；CABLE 120；INFRA 193；ZPM 2；ZNRO 1", "保持 1018", "如何分区、布点、连线和配置容量"],
            ["光纤交付表", "98 个 PBO 盒计划；逐纤路由 984 条 ABONNE", "盒计划合计 998", "端口、束管、纤芯和接续状态如何落表"],
        ],
        [2.1, 6.3, 4.1, 4.4],
    )
    add_caption(document, "表 1　三个证据层次及其控制数；1018／998／984 不应被自动抹平。")

    add_heading(document, "2. 文件关系、职责与主键")
    add_paragraph(document, "同一对象在不同文件中的出现方式不同，关联顺序应优先使用正式标识符，其次使用明确端点拓扑，最后才使用带距离证据的空间推导。")
    add_table(
        document,
        ["资料", "主要职责", "关键对象／键", "使用限制"],
        [
            ["场勘 Shape", "SITE、IMB 的位置、地址、住宅/商用需求", "IMB.CODE；SITE.CODE", "不要读取后续设计字段作为输入真值"],
            ["完整设计 Shape", "八图层空间成果、设备属性、线路端点和服务区", "CODE；ORIGINE；EXTREMITE；CODE_INFRA；REF_PM", "完整设计是隐藏真值，不代表所有字段都可直接从场勘生成"],
            ["Plan_de_Baie", "机架、托盘和端口布局", "PM／TDI／端口位置", "需与 Routes_Optiques 的起点联合使用"],
            ["Plans_de_Boite", "每个 BPE/PBO 的纤芯状态与接续展开", "盒编号；光缆；束管；纤芯；状态", "EPISSURE 单元格数不等于 GIS.NB_SPLICES"],
            ["Routes_Optiques", "PM 到 PBO 的逐纤逻辑路径", "PM＋Tiroir＋Tube＋F；Destination", "只能解释已列出的 984 条 ABONNE 路由"],
            ["Synoptique", "逻辑总览与图面核对", "PM、盒、光缆及 IMB/PBO 标注", "适合作为桥接证据，不应替代明细表"],
        ],
        [3.0, 5.0, 4.5, 5.3],
    )
    add_caption(document, "表 2　文件职责与推荐关联键。")
    add_bullet(document, "主键：优先保留 CODE、Destination 等正式编号，不以显示文字或图形顺序充当主键。")
    add_bullet(document, "拓扑键：CABLE.ORIGINE／EXTREMITE 与 BOITE、SITE、PTECH 编号连接；CODE_INFRA 连接承载设施。")
    add_bullet(document, "空间推导：IMB 到多个 PBO 的重建采用 EPSG:32629 距离排序，并保存每段距离和累计需求；它是本数据集上的确定性逆向规则，不应冒充通用设计规范。")

    add_heading(document, "3. 从 IMB 需求到 PM、BPE、PBO、光缆和纤芯")
    steps = [
        ("3.1 需求基线", "从场勘 IMB 读取 NB_LOC_RES、NB_LOC_PRO 和 NB_LOC_TOT。51 个 IMB 合计 1018，且完整设计保持相同需求。BPE_CODE 在场勘侧为空、完整设计侧被填写，因此属于设计结果，不得作为候选设计输入。"),
        ("3.2 PM／ZPM 分配", "完整设计建立两个 PM 服务区，ZPM.NB_PRISES 分别为 536 和 482，合计 1018。服务区边界是空间成果；PM 归属还要同时校验 BOITE.REF_PM、CABLE.REF_PM 和 Routes_Optiques.PM。"),
        ("3.3 PBO 数量与容量", "按建筑附近 PBO 的距离由近到远累计 NB_LOGEMEN，可复算得到 49 个 IMB 对应两个 PBO、2 个 IMB 对应一个 PBO，并且每个建筑的 PBO 需求合计等于 NB_LOC_TOT。IMB.BPE_CODE 只保留其中一个 PBO，因此开发模型必须使用独立 1:N 关联表。"),
        ("3.4 BPE 与光缆拓扑", "PBO 由配线光缆接入，BPE 承担分支或过路。光缆的 ORIGINE、EXTREMITE、CODE_INFRA 形成可检查的空间拓扑。CABLE_AMON 使用另一套命名，现有文件不能仅凭字符串完成映射。"),
        ("3.5 容量与余量", "设备和光缆同时保留 CAPACITE、NB_FIBRE_U、NB_FIBRE_D 等汇总字段；这些汇总要与下游需求、盒计划和逐纤路由分开核算，出现差异时报告来源和值，不能用一个表覆盖另一个表。"),
        ("3.6 束管、纤芯与熔接", "Routes_Optiques 给出 PM、托盘、束管、纤芯、光缆、途经盒和状态序列；Plans_de_Boite 展开盒内纤芯状态。智能设计需要生成独立的 FIBRE_ROUTE、SPLICE 和 RACK_PORT 关联记录，再汇总回 GIS，而不是把逐纤明细塞入八图层。"),
    ]
    for heading, text in steps:
        add_heading(document, heading, level=2)
        add_paragraph(document, text)

    add_heading(document, "4. 八大 GIS 图层与关联表的边界")
    add_table(
        document,
        ["图层／表", "主要信息", "主要来源", "不得混入／必须外置"],
        [
            ["SITE", "NRO/PM 设备位置与属性", "场勘 SITE＋完整设计新增 PM", "机架端口明细"],
            ["IMB", "建筑位置、地址、用户需求", "场勘", "完整 PBO 列表和逐纤分配"],
            ["BOITE", "BPE/PBO 位置、类型、容量汇总", "完整设计＋计算", "盒内每根纤芯的熔接链"],
            ["PTECH", "杆、井、手孔等技术点", "完整设计/现网资源", "纤芯状态"],
            ["CABLE", "空间路径、端点、容量汇总", "路径设计＋容量计算", "逐束管逐纤占用"],
            ["INFRASTRUCTURE", "承载光缆的设施段", "场勘/现网＋设计", "端口和熔接"],
            ["ZPM", "PM 服务区与需求汇总", "设计划分＋需求汇总", "详细光路"],
            ["ZNRO", "NRO 总服务区", "设计边界＋需求汇总", "详细光路"],
            ["关联表", "RACK_PORT、FIBRE_ROUTE、SPLICE", "光纤交付 Excel", "不要求具备 GIS 几何"],
        ],
        [2.6, 5.0, 4.3, 5.5],
    )
    add_caption(document, "表 3　空间图层与非空间关联表的职责边界。")

    add_heading(document, "5. 光纤交付状态术语")
    add_paragraph(document, "以下词项确实出现在交付表中；中文解释用于开发建模，若无正式规范佐证仍需保留证据状态。")
    add_table(
        document,
        ["术语", "在交付表中的观察", "开发表示", "证据状态"],
        [
            ["ABONNE", "Routes_Optiques 目的端用户占纤行", "occupied/subscriber，参与已用纤芯计数", "SOURCE_FACT＋REVIEWED_RULE"],
            ["EPISSURE", "盒内或路径末端的接续状态", "splice 事件/状态；不得等同 NB_SPLICES", "SOURCE_FACT；含义需规范确认"],
            ["PASSAGE", "纤芯经过中间 BPE 的状态", "pass-through，不自动生成熔接", "HYPOTHESIS"],
            ["STOCKEE", "交付表中单独列示的存放状态", "stored，不能与 occupied 同时成立", "HYPOTHESIS"],
            ["RESERVE", "盒计划中的备用状态", "reserved，与可用 spare 口径分开", "HYPOTHESIS"],
        ],
        [3.0, 6.2, 6.0, 4.2],
    )
    add_caption(document, "表 4　状态词项：令牌存在是源事实，业务语义仍需规范或专家复核。")

    document.add_page_break()
    add_heading(document, "6. 三个真实对象的完整拆解")
    trace_titles = {
        "JAD-MAR-BAT-0003": "6.1 JAD-MAR-BAT-0003：完整双 PBO、双束管案例",
        "JAD-MAR-BAT-0001": "6.2 JAD-MAR-BAT-0001：计划 14、路由 12 的计数冲突",
        "JAD-MAR-BAT-0044": "6.3 JAD-MAR-BAT-0044：PBO0046 缺表且 PM 引用冲突",
    }
    for trace in baseline["example_traces"]:
        add_heading(document, trace_titles[trace["imb_id"]], level=2)
        add_paragraph(
            document,
            f"需求：住宅 {trace['demand']['residential']}、商用 {trace['demand']['business']}、合计 {trace['demand']['total']}；坐标 {trace['coordinates']['x']:.9f}, {trace['coordinates']['y']:.9f}。",
        )
        add_paragraph(document, f"空间与容量：PM/ZPM={', '.join(trace['pm_ids'])}；PBO={', '.join(trace['pbo_ids'])}。")
        capacity_rows = [
            [item["pbo_id"], item["ref_pm"], item["planned_demand"], item["capacity"], item["gis_used_fibres"]]
            for item in trace["pbo_capacity"]
        ]
        add_table(document, ["PBO", "PM", "需求", "容量", "GIS 已用"], capacity_rows, [5.0, 3.7, 2.2, 2.2, 2.8])
        for path_item in trace["optical_paths"]:
            if path_item.get("status") == "UNRESOLVED":
                add_bullet(document, f"{path_item['destination']}：Routes_Optiques 无记录，保持 UNRESOLVED。")
            else:
                add_bullet(
                    document,
                    f"{path_item['destination']}：{path_item['tray']}，束管 {path_item['tube']}，纤芯 {path_item['fibre']}；光缆链 {', '.join(path_item['cables'])}；设备链 {', '.join(path_item['devices'])}。",
                )
        add_paragraph(document, f"涉及 BPE：{', '.join(trace['bpe_ids']) or '无可确定记录'}；涉及光缆：{', '.join(trace['cable_ids'])}。")
        add_paragraph(document, f"冲突：{', '.join(trace['conflict_ids']) if trace['conflict_ids'] else '本案例未挂接专项冲突'}。")

    add_heading(document, "7. 冲突与不可直接对应项")
    add_paragraph(document, "下表是开发基线，不是待自动修复清单。系统应同时展示源值、来源和影响范围，由人工决定采用、解释或退回补资。")
    conflict_detail = {
        "EJA-CONFLICT-001": "GIS IMB=1018；盒计划=998；已路由 ABONNE=984",
        "EJA-CONFLICT-002": "缺 PBO-JAD-MAR-0046、PBO-JAD-MAR-0052",
        "EJA-CONFLICT-003": "PBO0031/0032/0036/0054/0088：14→12；PBO0062：16→12",
        "EJA-CONFLICT-004": "PBO0046、PBO0052 属 PM1；接入光缆 REF_PM=PM2",
        "EJA-CONFLICT-005": "BPE1007：GIS NB_SPLICES=38；工作簿 EPISSURE=96",
        "EJA-CONFLICT-006": "完整设计 ZPM=REF_SRO；审计副本 ZPM=REF_PM",
    }
    conflict_rows = []
    for item in baseline["known_conflicts"]:
        conflict_rows.append([item["conflict_id"], item["title"], conflict_detail[item["conflict_id"]], item["resolution"]])
    add_table(document, ["冲突ID", "冲突内容", "对象／数值", "处理要求"], conflict_rows, [2.7, 4.2, 5.8, 4.3])
    add_caption(document, "表 5　已确认的不一致与不可直接对应项。")

    add_heading(document, "8. 面向开发的落地要求")
    requirements = [
        "建立对象表、空间图层表和光纤关联表三层模型；所有关系带 source_reference、status、rule_id 和推导参数。",
        "候选设计输入只允许使用场勘、需求、现网资源和已审定规则；完整设计字段用于训练标签或隐藏真值时必须隔离，防止 BPE_CODE 等字段泄漏。",
        "以 IMB-PBO 独立关联表表达 1:N；不得把 IMB.BPE_CODE 当成完整关系，也不得因缺少第二个引用而自动删除第二个 PBO。",
        "发布前执行主键、端点、承载设施、连通性、PM 一致性、容量、重复占纤和互斥状态检查。",
        "冲突处理采用并存策略：保存 source_value、derived_value、source_file、object_id、conflict_id 和人工结论；不得静默覆盖。",
        "将完整设计作为隐藏真值时，评价拆分为对象匹配、拓扑正确、容量可行、逐纤唯一和证据可解释五类，不只比较几何重合。",
        "测试入口采用 EJA01测试场景.json 的 12 类变更；每次测试保留原始基线，变更只发生在副本或内存对象。",
    ]
    for text in requirements:
        add_bullet(document, text)
    add_paragraph(document, "禁止自动修复：PBO0046/PBO0052 缺失、1018/998/984 总量差、六个 PBO 计划/路由差、PM 引用冲突、NB_SPLICES/EPISSURE 口径差、CABLE_AMON 命名差异，均应保留为审查结果。", bold_lead="禁止自动修复：")

    add_heading(document, "附录 A：证据状态与来源")
    add_table(
        document,
        ["状态", "含义", "开发动作"],
        [
            ["SOURCE_FACT", "可从指定源文件直接读取", "原值保存；记录文件、图层/表、对象和字段"],
            ["DETERMINISTIC_DERIVATION", "输入和规则固定时可复算", "保存公式、参数、距离或聚合明细"],
            ["REVIEWED_RULE", "经本任务审阅确认的工程约束", "作为校验规则启用，并允许版本化"],
            ["HYPOTHESIS", "基于文件结构的合理解释但缺正式规范", "不得作为自动修复依据"],
            ["CONFLICT", "两个或多个证据不一致", "并存展示，进入人工审查"],
            ["UNRESOLVED", "当前证据无法建立可靠对应", "保留空值与原因，等待补资"],
        ],
        [4.2, 7.0, 8.2],
    )
    add_caption(document, "表 6　机器可读基线使用的六种证据状态。")
    add_heading(document, "A.1 关键源文件", level=2)
    source_entries = [
        "场勘：场勘设计图/场勘设计图/Plan_de_récolement/Shape/IMB.shp、SITE.shp。",
        "完整设计：完整设计图/Plan_de_récolement/Shape/SITE.shp、BOITE.shp、PTECH.shp、IMB.shp、CABLE.shp、INFRASTRUCTURE.shp、ZPM.shp、ZNRO.shp。",
        "审计副本：Plan_de_récolement/Shape/ZPM.shp（REF_PM），用于对照完整设计 ZPM.shp（REF_SRO）。",
        "光纤交付：EJA01_MRJ01_Routes_Optiques.xlsx、EJA01_MRJ02_Routes_Optiques.xlsx。",
        "盒计划：EJA01_MRJ01_Plans_de_Boite.xlsx、EJA01_MRJ02_Plans_de_Boite.xlsx。",
        "机架与总览：两个 PM 的 Plan_de_Baie.xlsx 与 Synoptique.xlsx。",
    ]
    for entry in source_entries:
        add_bullet(document, entry)
    add_paragraph(document, "完整路径、文件大小和 SHA-256 见工作簿“资料清单”和 EJA01开发基线.json。")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    document.save(output_path)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("baseline_json", type=Path)
    parser.add_argument("scenarios_json", type=Path)
    parser.add_argument("output_docx", type=Path)
    args = parser.parse_args()
    with args.baseline_json.open("r", encoding="utf-8") as handle:
        baseline = json.load(handle)
    with args.scenarios_json.open("r", encoding="utf-8") as handle:
        scenarios = json.load(handle)
    create_document(baseline, scenarios, args.output_docx.resolve())
    print("wrote EJA01 reverse-engineering DOCX")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
