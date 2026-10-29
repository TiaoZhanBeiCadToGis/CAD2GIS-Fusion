# -*- coding: utf-8 -*-
"""
utils.py — 通用工具函数

参照标准：[STD-08] 方向角转换、[STD-09] XData解析
"""

from __future__ import annotations

import json
import logging
import re
from math import atan2, degrees
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────────
# CODE(实例编号)正则 [STD-06 / 抽检闭环 instance_code]
# ──────────────────────────────────────────────────────────────
# 已知 FTTH 实例编号前缀白名单。旧正则 [A-Za-z]{2,4}\d{2,} 太宽,
# 会误收英文单词(Distribution-1/2 假码),#42→2026-07-24 改白名单。
# 这组缺省值只覆盖常见 FTTH 前缀；项目差异应通过配置扩展。
# 换数据前缀不同时改 config/default_config.yaml 的 code_prefixes,不改代码。
DEFAULT_CODE_PREFIXES: Tuple[str, ...] = (
    "PBO", "PB0", "PM", "BPE", "BPI", "PTO", "CDI", "CDR", "CRA", "CTR",
    "BAT", "UNF", "INF", "IMB", "CHA", "FAC", "NI", "INW", "INWI",
)


def build_code_regex(prefixes: Optional[List[str]] = None) -> re.Pattern:
    """从 CODE 前缀白名单编译正则。

    形态:PBO242 / PB01-1 / CDI-001 / JAD-MAR-BAT-0001。
    尾段必须是白名单前缀+数字(防英文单词误匹配),前导可带多段连字符(国家/项目段)。
    长度过滤(>=6)由调用方按需加,白名单本身已防 Distribution 类误匹配。
    """
    pfx = tuple(prefixes) if prefixes else DEFAULT_CODE_PREFIXES
    # 按长度降序避免短前缀吞长前缀(PB0 不该被 PB 抢)
    pfx_sorted = "|".join(sorted(pfx, key=len, reverse=True))
    # 可选前导段(字母+连字符,如 JAD-MAR-)+ 白名单前缀 + 数字 + 可选连字符数字段
    return re.compile(rf"(?:[A-Za-z]+(?:-[A-Za-z]+)*-)?(?:{pfx_sorted})-?\d+(?:-\d+)*")


# CODE 值模式:2-6位大写字母 + 至少2位数字 + 可选连字符数字段
# 与 semantic_mapper._fill_technical_fields 的 CODE 提取同源,
# 兜底匹配不在白名单内但结构合法的短码(如 PB242、PB01-1)。
# \d{2,} 天然防 Distribution-1 等英文假码(单数字不满足)。
_CODE_VALUE_RE = re.compile(r'^[A-Z]{2,6}\d{2,}(?:-\d+)*$')
_LONG_CODE_RE = re.compile(
    r"^[A-Z0-9]{2,}(?:-[A-Z0-9]{1,}){2,}$",
    re.I,
)


def extract_instance_code(text: str, prefixes: Optional[List[str]] = None) -> Optional[str]:
    """从文本提取 FTTH 实例编号(两阶段:白名单前缀 → CODE值模式兜底)。

    与 _fill_technical_fields 的 CODE 提取逻辑同源,但保留白名单优先
    (处理 JAD-MAR-BAT-0001 等带前导段的完整码),白名单未命中时用
    _CODE_VALUE_RE 兜底(PB242 等不在白名单但结构合法的短码)。

    Args:
        text: 待提取文本(块属性值或 TEXT 标注内容)
        prefixes: CODE 前缀白名单,默认 DEFAULT_CODE_PREFIXES

    Returns:
        匹配的实例编号,无匹配返回 None
    """
    if not text or not text.strip():
        return None
    text = text.strip()

    # 阶段1:白名单前缀(已知 FTTH 前缀,处理完整码 JAD-MAR-BAT-0001)
    code_re = build_code_regex(prefixes)
    m = code_re.search(text)
    if m:
        matched = m.group(0)
        if len(matched) >= 6:  # 白名单路径保守,避免短串误匹配
            return matched

    # 阶段2:CODE值模式兜底(2-6大写字母 + 2+数字 + 可选-数字段)
    # 长度下限4(=2字母+2数字),由正则本身保证,此处只拦空串
    if len(text) < 4:
        return None
    m = _CODE_VALUE_RE.match(text)
    if m:
        return m.group(0)

    # Golden contains multi-segment operational identifiers such as
    # IMB-UNF-BRD02-HCA03-001.  Require the entire value to be a code-shaped
    # token with at least one digit; this deliberately rejects ``Imm 01``
    # (a source building label handled by the IMB rule) and prose.
    if _LONG_CODE_RE.fullmatch(text) and any(char.isdigit() for char in text):
        return text

    return None


def cad_angle_to_gis_orientation(cad_angle_deg: float) -> float:
    """
    CAD角度 → GIS方向角 [STD-08]

    CAD: X轴正向=0°, 逆时针为正
    GIS: Y轴正向(正北)=0°, 顺时针为正

    公式: orientation = (90 - cad_angle) % 360
    """
    return (90.0 - cad_angle_deg) % 360.0


def compute_line_orientation(x1: float, y1: float,
                             x2: float, y2: float) -> float:
    """
    从线段首尾点计算GIS方向角 [STD-08]

    Returns:
        方向角 [0, 360)，正北为0°，顺时针
    """
    dx = x2 - x1
    dy = y2 - y1
    if abs(dx) < 1e-12 and abs(dy) < 1e-12:
        return 0.0
    cad_angle = degrees(atan2(dy, dx))
    return cad_angle_to_gis_orientation(cad_angle)


def parse_xdata(entity) -> Dict[str, Any]:
    """
    读取ezdxf实体的XData，按应用类型分组 [STD-09]

    对CASS数据特殊处理：extended_data_list[1] = CASS编码

    Returns:
        {
            "south": ["...", "131100", ...],   # 按appid分组
            "ZCPT": [...],
            "cass_code": "131100",             # CASS编码快捷字段
            "_full_xdata": "{...}"             # 完整JSON兜底
        }
    """
    result: Dict[str, Any] = {}
    all_xdata: Dict[str, List] = {}

    try:
        for app, data in entity.get_xdata():
            values = [v for c, v in data if c == 1000]
            all_xdata[app] = values
    except Exception:
        pass

    # CASS特殊处理 [STD-09]
    if "south" in all_xdata and len(all_xdata["south"]) > 1:
        result["cass_code"] = all_xdata["south"][1]

    # 完整JSON兜底 [STD-09]
    result["_full_xdata"] = json.dumps(
        {k: v for k, v in all_xdata.items()},
        ensure_ascii=False,
        default=str,
    )

    # 将各appid的值也存入结果
    for app, values in all_xdata.items():
        result[app] = values

    return result


def sanitize_layer_name(name: str) -> str:
    """清洗图层名，用于文件名和OGR图层名"""
    if not name:
        return "layer"
    import re
    s = re.sub(r"[^A-Za-z0-9_一-鿿 .\-]+", "_", str(name)).strip(" .")
    return s[:100] if s else "layer"


def safe_str(val: Any) -> Optional[str]:
    """安全转字符串，处理None和换行符"""
    if val is None:
        return None
    try:
        return str(val).replace("\r\n", "\n").replace("\r", "\n")
    except Exception:
        return None


def group_by_layer(primitives: list) -> Dict[str, list]:
    """按图层名分组CADPrimitive"""
    result: Dict[str, list] = {}
    for prim in primitives:
        result.setdefault(prim.layer, []).append(prim)
    return result


# ──────────────────────────────────────────────────────────────
# JSON 序列化(审计报告用,处理 dataclass/Enum/Path) [移植自队友 utils.py]
# ──────────────────────────────────────────────────────────────

def json_default(obj: Any) -> Any:
    """json.dumps 的 default 钩子:处理 dataclass/Enum/Path/集合等。

    - dataclass → asdict
    - Enum → .value
    - Path → str
    - set → sorted list
    - 其他有 __dict__ 的对象 → __dict__
    """
    import dataclasses
    from enum import Enum
    from pathlib import Path
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return dataclasses.asdict(obj)
    if isinstance(obj, Enum):
        return obj.value
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, (set, frozenset)):
        return sorted(obj, key=lambda x: str(x))
    if hasattr(obj, "__dict__"):
        # 兜底:取实例属性(跳过私有/几何等不可序列化对象)
        out = {}
        for k, v in vars(obj).items():
            if k.startswith("_"):
                continue
            try:
                out[k] = v
            except Exception:
                out[k] = str(v)
        return out
    return str(obj)


def dump_json(obj: Any, *, indent: int = 2, ensure_ascii: bool = False) -> str:
    """序列化为 JSON 字符串,用 json_default 处理 dataclass/Enum/Path。"""
    return json.dumps(obj, default=json_default, indent=indent,
                      ensure_ascii=ensure_ascii)


# ──────────────────────────────────────────────────────────────
# 坐标系类型检测(CAD 输入,只读 header + 坐标量级,不写 EPSG)
# ──────────────────────────────────────────────────────────────
# 用户口径:不重投影,沿用图纸现有坐标系,甲方自主适配。
# 所以这里只"检测+标注",不把推断 EPSG 写进要素级 SOURCE_CRS
# (带号未确证,写了会误导甲方拿错值重投影偏几百公里)。
# 检测结果仅入报告 crs 块的 detected 字段,供使用者了解"输出沿用
# 图纸原坐标、带真实地理投影但 EPSG 未标、需自行配准"。
#
# $INSUNITS 取值:1=英寸/2=英尺/4=mm/5=cm/6=米/13=度/14=度分秒
_INSUNIT_NAME: Dict[int, str] = {
    1: "inches", 2: "feet", 4: "mm", 5: "cm",
    6: "meters", 13: "degrees", 14: "degrees",
}

# 坐标量级阈值(经验值,区分地理/投影米/Web Mercator/本地)
_GEO_X_LIMIT = 180.0     # 经度 ±180
_GEO_Y_LIMIT = 90.0      # 纬度 ±90
_GEO_SPAN_LIMIT = 5.0    # 地理坐标单图跨度一般 <5°
_UTM_EAST_MAX = 834000.0  # UTM 单带 easting 上限(中央经线 ±500km + 缓冲)
_WEBMERC_ABS_LIMIT = 1.0e7  # Web Mercator easting/northing 可达 ±2.1e7,>1e7 判疑似
_LOCAL_SPAN_LIMIT = 5000.0  # 跨度 <5km 且量级小 → 疑似本地工程相对坐标


def _is_sentinel_extent(extmin: Any, extmax: Any) -> bool:
    """EXTMIN/EXTMAX 是 ezdxf 未更新的哨兵值则 True。

    ezdxf new() 不更新这俩,默认 EXTMIN=(1e20,...) / EXTMAX=(-1e20,...),
    即 extmin.x >= extmax.x 是哨兵特征(正常范围 extmin < extmax)。
    """
    try:
        return float(extmin[0]) >= float(extmax[0])
    except Exception:
        return True


def _find_utm_candidates(center_x: float, center_y: float) -> List[int]:
    """反查 UTM 候选带 EPSG 列表(不写死单值)。

    用 pyproj 把投影中心反查到 (lon, lat),保留反查结果合理的带。
    带号无法从 easting/northing 单值确证(实测摩洛哥 UTM 28/29/30 反查
    lat 都≈33),所以返回候选列表,留给甲方确认。

    半球消歧:northing 3.7M 在北半球 UTM 反查得 lat≈+33(合理),在南
    半球 UTM 反查得 lat≈-56(也"合理"但是错配——同一坐标不会同时属
    南北半球)。通信工程图北半球居多,且北半球 UTM northing∈[0, 1e7]、
    南半球为避免负数加了 1e7 偏移(northing 常近 1e7)。故策略:北半球
    带(326xx)反查得 lat>0 即收;若任一北半球带给出合理 lat,则不再
    收南半球带(避免假阳性);仅当北半球带全部反查失败才退回南半球带。
    """
    try:
        from pyproj import Transformer
    except ImportError:
        return []

    north: List[int] = []
    south: List[int] = []
    for epsg in (32628, 32629, 32630, 32631, 32728, 32729, 32730, 32731):
        try:
            t = Transformer.from_crs(f"EPSG:{epsg}", "EPSG:4326", always_xy=True)
            lon, lat = t.transform(center_x, center_y)
        except Exception:
            continue
        if not (-180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
            continue
        if epsg // 100 == 326:  # 北半球带
            if lat > 0.0:
                north.append(epsg)
        else:  # 南半球带
            if lat < 0.0:
                south.append(epsg)
    # 北半球带给出合理 lat → 只信北半球(避免南半球假阳性)
    return sorted(north) if north else sorted(south)


def detect_crs(doc) -> Dict[str, Any]:
    """检测 DXF 文档的坐标系类型(只读 header + 坐标量级,不写 EPSG)。

    Args:
        doc: ezdxf 文档对象(input_parser.parse_dxf 持有)

    Returns:
        dict:
          insunits: int|None        # $INSUNITS 原值
          unit: str                 # meters/degrees/unknown
          coord_type: str           # geographic/projected_meters/
                                    #   web_mercator_likely/local_unknown/unknown
          center: [x, y]|None       # 图幅中心
          extent: {xmin,xmax,ymin,ymax}|None
          candidate_epsg: list[int] # UTM 候选带(投影米时,不写死单值)
          note: str                 # 中文人类可读说明,报告 HTML 直接展示

    全程 try/except:任一步异常返回 coord_type="unknown",不抛(检测挂了
    不能影响 pipeline 主流程)。
    """
    try:
        header = doc.header
        insunits = header.get("$INSUNITS", None)
        unit = _INSUNIT_NAME.get(insunits, "unknown") if insunits is not None else "unknown"

        # Prefer an embedded AcDbGeoData definition over coordinate-magnitude
        # guesses.  A Local Grid drawing needs an affine design→projected-grid
        # transform before the declared EPSG CRS can be assigned.
        geodata = next(
            (entity for entity in getattr(doc, "objects", [])
             if entity.dxftype() == "GEODATA"),
            None,
        )
        embedded = None
        if geodata is not None:
            definition = str(getattr(geodata, "coordinate_system_definition", "") or "")
            from .crs_resolution import embedded_epsg
            epsg = embedded_epsg(definition)
            design = getattr(geodata.dxf, "design_point", None)
            reference = getattr(geodata.dxf, "reference_point", None)
            north = getattr(geodata.dxf, "north_direction", None)
            coordinate_type = int(getattr(geodata.dxf, "coordinate_type", 0) or 0)
            embedded = {
                "present": True,
                "epsg": epsg,
                "coordinate_type": coordinate_type,
                "coordinate_type_name": {
                    0: "unknown", 1: "local_grid", 2: "projected_grid", 3: "geographic"
                }.get(coordinate_type, "unknown"),
                "design_point": [float(design[0]), float(design[1])] if design is not None else None,
                "reference_point": [float(reference[0]), float(reference[1])] if reference is not None else None,
                "north_direction": [float(north[0]), float(north[1])] if north is not None else None,
                "horizontal_unit_scale": float(
                    getattr(geodata.dxf, "horizontal_unit_scale", 1.0)
                ),
                "geo_rss": str(getattr(geodata.dxf, "geo_rss_tag", "") or ""),
                "crs_name": "",
                "requires_local_grid_transform": coordinate_type == 1,
            }
            name_match = re.search(
                r"<ProjectedCoordinateSystem\s+id=\"([^\"]+)\"", definition, re.I
            )
            if name_match:
                embedded["crs_name"] = name_match.group(1)

        extmin = header.get("$EXTMIN")
        extmax = header.get("$EXTMAX")
        # 哨兵值兜底:ezdxf new()/saveas() 不更新 EXTMIN/EXTMAX,回退 bbox 回算
        if _is_sentinel_extent(extmin, extmax):
            try:
                from ezdxf import bbox as _bbox
                ext = _bbox.extents(doc.modelspace())
                extmin = ext.extmin
                extmax = ext.extmax
            except Exception:
                extmin, extmax = None, None

        if extmin is None or extmax is None:
            result = _unknown_result(insunits, unit, "无坐标范围(空文档或 header 缺失)")
            if embedded: result['embedded_geodata'] = embedded
            return _with_crs_priority(result)

        xmin, ymin = float(extmin[0]), float(extmin[1])
        xmax, ymax = float(extmax[0]), float(extmax[1])
        # 再次校验回退后是否仍为哨兵(空 modelspace 时 bbox 也是哨兵)
        if xmin >= xmax or ymin >= ymax:
            result = _unknown_result(insunits, unit, "无有效坐标范围(空 modelspace)")
            if embedded: result['embedded_geodata'] = embedded
            return _with_crs_priority(result)

        cx = (xmin + xmax) / 2.0
        cy = (ymin + ymax) / 2.0
        xspan = xmax - xmin
        yspan = ymax - ymin
        extent = {"xmin": xmin, "xmax": xmax, "ymin": ymin, "ymax": ymax}

        # 量级判定(按 easting 优先级:Web Mercator > 地理 > 投影米 > 本地)
        abs_max = max(abs(xmin), abs(xmax), abs(ymin), abs(ymax))
        coord_type = "unknown"
        candidate_epsg: List[int] = []

        if (abs(cx) <= _GEO_X_LIMIT and abs(cy) <= _GEO_Y_LIMIT
                and xspan < _GEO_SPAN_LIMIT and yspan < _GEO_SPAN_LIMIT):
            # 经纬度地理坐标(如 EPSG:4326)
            coord_type = "geographic"
            note = "检测到地理坐标(经纬度,疑似 EPSG:4326)"
        elif abs_max > _WEBMERC_ABS_LIMIT:
            # easting/northing 绝对值超 1e7 → 疑似 Web Mercator(3857)
            # 全球墨卡托绝对 easting 可超 1e7；UTM easting 通常不超过 83.4 万。
            coord_type = "web_mercator_likely"
            note = "检测到 Web Mercator 量级坐标(疑似 EPSG:3857·全球墨卡托米·需人工确认)"
        elif (abs(cx) <= _UTM_EAST_MAX and 1.0e5 <= abs_max <= _WEBMERC_ABS_LIMIT
              and abs(cx) > _GEO_X_LIMIT):
            # 投影米(UTM 量级:easting ~1e5-8e5,northing ~1e6-1e7)
            coord_type = "projected_meters"
            candidate_epsg = _find_utm_candidates(cx, cy)
            if candidate_epsg:
                cands = "/".join(str(e) for e in candidate_epsg)
                note = f"检测到投影米坐标(疑似 UTM,候选 EPSG:{cands}·带号未确证需配准)"
            else:
                note = "检测到投影米坐标(疑似 UTM,带号未确证需配准)"
        elif xspan < _LOCAL_SPAN_LIMIT and yspan < _LOCAL_SPAN_LIMIT and abs_max < 1.0e5:
            # 跨度小且量级小 → 疑似本地工程相对坐标
            coord_type = "local_unknown"
            note = "检测到本地小范围坐标(疑似工程相对坐标·需人工确认坐标系)"
        else:
            coord_type = "unknown"
            note = "坐标量级无法判定坐标系类型(需人工确认)"

        result = {
            "insunits": insunits,
            "unit": unit,
            "coord_type": coord_type,
            "center": [cx, cy],
            "extent": extent,
            "candidate_epsg": candidate_epsg,
            "note": note,
        }
        # A zone-prefixed Gauss easting (e.g. 35,594,894) is not evidence
        # for Web Mercator. Expose multiple datum/axis hypotheses only.
        from .crs_candidates import gauss_candidates
        gauss = gauss_candidates(extent)
        if gauss and not (embedded and embedded.get('epsg')):
            result['gauss_candidates'] = gauss
            result['candidate_epsg'] = sorted(set(result['candidate_epsg']) | {r['epsg'] for r in gauss})
            if abs_max > 20037509:
                result['coord_type'] = 'gauss_kruger_zone_candidate'
            result['note'] = '坐标存在高斯带号候选；基准、带宽及 XY 轴序尚未确认，不能自动指定 EPSG。'
        if embedded:
            result["embedded_geodata"] = embedded
            if embedded.get("epsg"):
                result["detected_epsg"] = embedded["epsg"]
                result["confidence"] = "source_confirmed"
                result["note"] = (
                    f"DXF GEODATA 明确声明 EPSG:{embedded['epsg']} "
                    f"({embedded.get('crs_name') or 'embedded CRS'}); "
                    + ("需先执行本地网格参考点/北向变换" if embedded["requires_local_grid_transform"]
                       else "坐标已是声明投影网格")
                )
        from .coordinate_diagnostics import diagnose_coordinate_evidence
        from .coordinate_anchors import extract_named_coordinate_anchors
        diagnostics = diagnose_coordinate_evidence(doc)
        result['coordinate_evidence'] = diagnostics
        result['named_coordinate_anchors'] = extract_named_coordinate_anchors(doc)
        from .reference_grid import reference_frames
        result['source_reference_frames'] = reference_frames(doc)
        if diagnostics['declared_local_crs'] and not (embedded and embedded.get('epsg')):
            result['magnitude_candidates_rejected'] = result['candidate_epsg']
            result['candidate_epsg'] = []
            result['coord_type'] = 'source_declared_local'
            result['note'] = '源图明确声明独立坐标系；仅凭坐标量级不能指定 EPSG，需控制点或转换参数。'
        if diagnostics['schematic_length_evidence']:
            result['note'] += ' 源图部分线路为示意长度，见坐标证据中的片区和图元；这些线路不能用单一投影恢复实测路由。'
        return _with_crs_priority(result)
    except Exception as ex:
        logger.debug("detect_crs 失败: %s", ex)
        return _unknown_result(None, "unknown", f"检测失败: {ex}")


def _with_crs_priority(result):
    from .crs_resolution import resolve_source_crs
    try:
        resolution = resolve_source_crs(result)
        result['priority_resolution'] = resolution
        if resolution['selected_epsg']:
            result['detected_epsg'] = resolution['selected_epsg']
            result['confidence'] = 'source_confirmed'
            if resolution.get('authority') == 'SOURCE_TEXT_EPSG':
                result['note'] = f"源坐标声明 EPSG:{resolution['selected_epsg']}；优先于地名和坐标量级候选。"
    except ValueError as ex:
        result['priority_resolution'] = {'status':'DECLARATION_CONFLICT_OR_INVALID', 'reason':str(ex)}
        result.pop('detected_epsg', None)
    return result


def _unknown_result(insunits: Optional[int], unit: str, note: str) -> Dict[str, Any]:
    """构造 coord_type=unknown 的兜底结果。"""
    return {
        "insunits": insunits,
        "unit": unit,
        "coord_type": "unknown",
        "center": None,
        "extent": None,
        "candidate_epsg": [],
        "note": note,
    }
