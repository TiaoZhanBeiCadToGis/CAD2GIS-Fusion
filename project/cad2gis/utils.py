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
# 摩洛哥 AGA 实测:PBO(Slimbox 箱体 74 次)+ PB0(PB01-1 变体 2 次)。
# 换数据前缀不同时改 config/default_config.yaml 的 code_prefixes,不改代码。
DEFAULT_CODE_PREFIXES: Tuple[str, ...] = (
    "PBO", "PB0", "PM", "BPE", "BPI", "PTO", "CDI", "BAT",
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
