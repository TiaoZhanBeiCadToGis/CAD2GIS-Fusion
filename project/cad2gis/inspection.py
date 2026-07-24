# -*- coding: utf-8 -*-
"""
inspection.py — 抽检正确率闭环的消费侧(读已标注 CSV → 算正确率 → 回写规则 → 重跑对比)

sample_for_inspection.py 生成待标注 CSV,本模块消费已标注的 CSV:
  - compute_accuracy          分批+分层算抽检正确率(Wilson 95% CI)
  - errors_to_corrections     IS_CORRECT=0 行 → active_learning 的 (sample, correction)
  - apply_corrections         薄封装 ActiveLearner.feedback + update_rules
  - recompute_against_labels  重跑后按 handle 锚定复算正确率(after 数)
  - heuristic_label_row       代理标签器(仅演示,产物须明确标 heuristic)

口径:
  - 无配对真值下,抽检正确率是唯一能落地的"正确率数字"(见 docs/progress/project_status.md §4.1)。
  - 自动率≠正确率(见 docs/progress/HANDOFF.md §"已解决的核心难点 1"):自动率高的那批可能分错没人拦,
    本模块回答"分错多少"。
  - IS_CORRECT=='2'/无标签行排除出分母(防污染,与抽样排除 IGNORED_LAYOUT 同理)。

CSV 列契约沿用 scripts/sample_for_inspection.py 的 COLUMNS:
  BATCH/HANDLE/FEATURE_TYPE/STANDARD_CODE/CONFIDENCE/SOURCE/LAYER/GEOMETRY_TYPE/
  TEXT_CONTENT/INSTANCE_CODE/CONFLICT_HINT/LLM_HINT/EVIDENCE/
  IS_CORRECT/CORRECT_TYPE/CORRECT_CODE/NOTE
"""
from __future__ import annotations

import csv
import logging
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .active_learning import ActiveLearner
from .models import ExtCode

logger = logging.getLogger(__name__)

# 语义命中 evidence kind(自动接受=大概率对)
# 与 semantic_mapper.SEMANTIC_HIT_MATCH_TYPES 对齐(见 semantic_mapper.py:46-52)。
SEMANTIC_HIT_KINDS = frozenset({
    "exact_layer", "code_prefix", "layer_keyword", "xdata_pattern", "text_pattern",
})
# 几何兜底/未命中(=大概率错或待人工)
GEOMETRY_FALLBACK_KINDS = frozenset({"geometry_pattern", "none"})


# ──────────────────────────────────────────────────────────────
# Wilson 置信区间(小样本正确率估计,无新依赖)
# ──────────────────────────────────────────────────────────────

def wilson_interval(k: int, n: int, z: float = 1.96) -> Tuple[float, float]:
    """二项比例的 Wilson 95% 置信区间。

    k=成功(对)数,n=总数。n=0 返回 (0,0)。
    小样本下比朴素 k/n ± 正态假设更稳(覆盖率更接近标称 95%)。
    """
    if n <= 0:
        return 0.0, 0.0
    p = k / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, center - half), min(1.0, center + half)


# ──────────────────────────────────────────────────────────────
# CSV 读取
# ──────────────────────────────────────────────────────────────

def load_inspection_csv(path) -> List[Dict[str, str]]:
    """读 utf-8-sig 抽检 CSV(Excel 直接打开不乱码)。返回原始字符串 dict 列表。"""
    with open(Path(path), "r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


# ──────────────────────────────────────────────────────────────
# name → code 反表(多源合并,容忍同义)
# ──────────────────────────────────────────────────────────────

def build_name_to_code(config) -> Dict[str, str]:
    """从中文名(光缆/机房/箱体...)反查 standard_code。

    多源合并:
      - default_rules.json 各 target_name→target_code(别名源:基站/光交箱/...)
      - standard_categories(主,权威):config.get('standard_categories') 的 name→code

    同名冲突时 standard_categories 优先(后写覆盖)。
    全代码库无现成 name→code 反查(semantic_mapper._code_to_name 是正向 code→name),需自建。
    注意:standard_categories 用"站点",规则表用"基站"——同义不同名,本表把两者都映到 4102011。
    """
    n2c: Dict[str, str] = {}
    # 别名源先填
    rules = getattr(config, "rules", {}) or {}
    for key in ("text_patterns", "geometry_patterns",
                "code_prefix_rules", "layer_keyword_rules"):
        for item in rules.get(key, []) or []:
            name = (item.get("target_name") or "").strip()
            code = (item.get("target_code") or "").strip()
            if name and code:
                n2c.setdefault(name, code)
    # 主源(权威)覆盖
    for cat in (config.get("standard_categories") or []):
        if isinstance(cat, dict):
            name = (cat.get("name") or "").strip()
            code = (cat.get("code") or "").strip()
            if name and code:
                n2c[name] = code
    return n2c


def _code_to_name(code: str, name_to_code: Dict[str, str]) -> str:
    """code → 任一名(线性扫,数据小)。供 text/geometry 规则补 target_name。"""
    for name, c in name_to_code.items():
        if c == code:
            return name
    return ""


def _code_match(sys_code: str, correct_code: str) -> bool:
    """编码匹配:全等,或前6位(分类码)相等容忍第7位扩展码差异。"""
    s = (sys_code or "").strip()
    c = (correct_code or "").strip()
    if not s or not c:
        return False
    if s == c:
        return True
    # 容忍扩展码:比共同前缀(至少6位分类码)
    m = min(len(s), len(c))
    if m >= 6 and s[:6] == c[:6]:
        return True
    # 短码前缀(人工可能只填6位分类码)
    return s.startswith(c) or c.startswith(s)


# ──────────────────────────────────────────────────────────────
# 单行对错判定(handle 锚定,可跨重跑复算)
# ──────────────────────────────────────────────────────────────

def row_correctness(row: Dict[str, str], name_to_code: Dict[str, str]) -> Optional[bool]:
    """判一行抽检样本对错。

    优先级:
      1. CORRECT_TYPE/CORRECT_CODE 非空(人工给了正确答案):
         对 ⇔ 系统 STANDARD_CODE 与正确 code 匹配(_code_match 容忍扩展码);
         CORRECT_CODE 空 时用 CORRECT_TYPE 经 name_to_code 转 code;
         转不出 code 则退化字符串比 CORRECT_TYPE==FEATURE_TYPE。
      2. 回退 IS_CORRECT in {'0','1'} 直接取。
      3. IS_CORRECT=='2' 或无标签 → None(不计入分母,防污染)。
    """
    cc = (row.get("CORRECT_CODE") or "").strip()
    ct = (row.get("CORRECT_TYPE") or "").strip()
    sys_code = (row.get("STANDARD_CODE") or "").strip()
    sys_ft = (row.get("FEATURE_TYPE") or "").strip()
    is_correct = (row.get("IS_CORRECT") or "").strip()

    if ct or cc:
        correct_code = cc or name_to_code.get(ct)
        if correct_code:
            return _code_match(sys_code, correct_code)
        # CORRECT_TYPE 查不到 code,退化字符串比
        if ct and sys_ft:
            return ct == sys_ft
        # 给了 CORRECT_TYPE 但查不到 code 且系统无 feature_type → 看显式 IS_CORRECT
        if is_correct == "1":
            return True
        if is_correct == "0":
            return False
        return None

    if is_correct in ("0", "1"):
        return is_correct == "1"
    return None


def is_labeled(row: Dict[str, str]) -> bool:
    """是否有定论标签(算分母前过滤)。IS_CORRECT∈{0,1} 或 CORRECT_TYPE 非空。"""
    ic = (row.get("IS_CORRECT") or "").strip()
    ct = (row.get("CORRECT_TYPE") or "").strip()
    return ic in ("0", "1") or bool(ct)


# ──────────────────────────────────────────────────────────────
# 正确率计算
# ──────────────────────────────────────────────────────────────

def _bucket_stats(rows: List[Dict[str, str]],
                  name_to_code: Dict[str, str]) -> Dict[str, Any]:
    n = len(rows)
    correct = sum(1 for r in rows if row_correctness(r, name_to_code) is True)
    lo, hi = wilson_interval(correct, n)
    return {
        "correct": correct,
        "total": n,
        "rate": round(correct / n, 4) if n else 0.0,
        "ci_low": round(lo, 4),
        "ci_high": round(hi, 4),
    }


def compute_accuracy(rows: List[Dict[str, str]],
                     name_to_code: Dict[str, str]) -> Dict[str, Any]:
    """分批(auto/review/总体)+ 按 FEATURE_TYPE 分层算抽检正确率。

    IS_CORRECT=='2'/无标签行排除出分母(防污染)。
    错误行按 NOTE 聚类根因(定位系统性错误)。
    """
    labeled = [r for r in rows if is_labeled(r)]
    auto = [r for r in labeled if (r.get("BATCH") or "").strip() == "auto"]
    review = [r for r in labeled if (r.get("BATCH") or "").strip() == "review"]

    by_ft: Dict[str, List[Dict[str, str]]] = {}
    for r in labeled:
        ft = (r.get("FEATURE_TYPE") or "UNCLASSIFIED").strip() or "UNCLASSIFIED"
        by_ft.setdefault(ft, []).append(r)

    causes: Dict[str, int] = {}
    for r in labeled:
        if row_correctness(r, name_to_code) is False:
            note = (r.get("NOTE") or "").strip() or "(未填根因)"
            causes[note] = causes.get(note, 0) + 1

    return {
        "overall": _bucket_stats(labeled, name_to_code),
        "auto": _bucket_stats(auto, name_to_code),
        "review": _bucket_stats(review, name_to_code),
        "by_feature_type": {
            ft: _bucket_stats(rs, name_to_code) for ft, rs in sorted(by_ft.items())
        },
        "error_causes": dict(sorted(causes.items(), key=lambda x: -x[1])),
    }


# ──────────────────────────────────────────────────────────────
# 错误行 → active_learning 修正输入
# ──────────────────────────────────────────────────────────────

def _to_float(v: Any) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def errors_to_corrections(
    rows: List[Dict[str, str]],
    name_to_code: Dict[str, str],
) -> Tuple[List[Tuple[Dict[str, Any], Dict[str, Any]]], int]:
    """IS_CORRECT=0(错)行 → active_learning 的 [(sample, correction)]。

    rule_type 决策:有非空 LAYER → layer(review 批多为未命中规则走几何兜底,
    补 layer 规则正是修复);否则有 TEXT_CONTENT → text;否则 geometry。
    correct_standard_code:CORRECT_CODE 或 name_to_code[CORRECT_TYPE],都没有则跳过。
    correct_ext_code:由 GEOMETRY_TYPE 经 ExtCode.from_geometry_type 推。

    Returns: (corrections, skipped)——skipped=查不到正确 code 而跳过的行数。
    """
    out: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
    skipped = 0
    for r in rows:
        if row_correctness(r, name_to_code) is not False:
            continue
        ct = (r.get("CORRECT_TYPE") or "").strip()
        cc = (r.get("CORRECT_CODE") or "").strip()
        layer = (r.get("LAYER") or "").strip()
        geom = (r.get("GEOMETRY_TYPE") or "").strip()
        text = (r.get("TEXT_CONTENT") or "").strip()
        code = cc or (name_to_code.get(ct) if ct else "")
        if not code:
            skipped += 1
            continue

        if layer:
            rule_type = "layer"
        elif text:
            rule_type = "text"
        else:
            rule_type = "geometry"

        sample = {
            "handle": r.get("HANDLE", ""),
            "layer": layer,
            "geometry_type": geom,
            "text_content": text,
            "feature_type": r.get("FEATURE_TYPE", ""),
            "standard_code": r.get("STANDARD_CODE", ""),
            "confidence": _to_float(r.get("CONFIDENCE")),
            "source": r.get("SOURCE", ""),
            "review_required": True,
            "llm_hint": (r.get("LLM_HINT") or "") or None,
            "conflict_hint": (r.get("CONFLICT_HINT") or "") or None,
            "evidence": r.get("EVIDENCE", ""),
        }
        name = ct or _code_to_name(code, name_to_code)
        correction = {
            "rule_type": rule_type,
            "correct_standard_code": code,
            "correct_feature_type": name,
            "correct_ext_code": int(ExtCode.from_geometry_type(geom)),
        }
        out.append((sample, correction))
    return out, skipped


# ──────────────────────────────────────────────────────────────
# 应用修正(薄封装 active_learning)
# ──────────────────────────────────────────────────────────────

def apply_corrections(
    corrections: List[Tuple[Dict[str, Any], Dict[str, Any]]],
    feedback_log: str,
    layer_mapping_path: Optional[str] = None,
    rules_json_path: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """把 corrections 逐条写反馈日志 → update_rules 回写规则库。

    apply=False(默认)dry_run 只统计;apply=True 才写盘。
    去重由 active_learning 负责:layer 规则 key=(source_layer,geometry_type),
    **既有行跳过不覆盖**(append-only-new-keys,已知限制——既有错误规则需手改)。
    """
    learner = ActiveLearner(threshold=0.6, feedback_log=str(feedback_log))
    for sample, correction in corrections:
        learner.feedback(sample, correction)
    return learner.update(
        layer_mapping_path=layer_mapping_path,
        rules_json_path=rules_json_path,
        apply=apply,
    )


# ──────────────────────────────────────────────────────────────
# 重跑后按 handle 锚定复算(after 数)
# ──────────────────────────────────────────────────────────────

def recompute_against_labels(
    semantic_results: List[Any],
    labels_by_handle: Dict[str, Dict[str, str]],
    name_to_code: Dict[str, str],
) -> Dict[str, Any]:
    """重跑后拿新 ctx.semantic_results,按 handle 对齐原标签复算正确率。

    标签不变(原 CSV 的 CORRECT_TYPE/CORRECT_CODE/IS_CORRECT),只变系统输出
    (新 result 的 feature_type/standard_code)。返回 compute_accuracy 全结构。
    """
    new_by_handle = {r.handle: r for r in semantic_results if getattr(r, "handle", None)}
    labeled: List[Dict[str, str]] = []
    missing = 0
    for h, row in labels_by_handle.items():
        new = new_by_handle.get(h)
        if new is None:
            missing += 1
            continue
        r = dict(row)
        r["FEATURE_TYPE"] = getattr(new, "feature_type", "") or ""
        r["STANDARD_CODE"] = getattr(new, "standard_code", "") or ""
        labeled.append(r)
    stats = compute_accuracy(labeled, name_to_code)
    stats["handles_missing_in_rerun"] = missing
    return stats


# ──────────────────────────────────────────────────────────────
# 代理标签器(仅演示,非人工真值)
# ──────────────────────────────────────────────────────────────

def heuristic_label_row(result: Any) -> Optional[Dict[str, str]]:
    """启发式代理标签(仅演示闭环闭合,产物须明确标 heuristic)。

    扫 result.evidence 的 kind:
      - 含语义命中(exact_layer/code_prefix/layer_keyword/xdata/text)→ IS_CORRECT=1
      - 纯 geometry_pattern/none(几何兜底/未命中)→ IS_CORRECT=0,CORRECT_TYPE 留空
        (标"几何兜底,待人工定类型"——启发式不敢替人猜类型)
      - IGNORED_LAYOUT → None(跳过,不计入)
      - 无 evidence/其他 → IS_CORRECT=2(不确定,排除出分母)

    口径红线:这是 evidence 驱动的代理标签,不是人工真值。
    exact_layer 判对是因为图层名精确匹配规则可信;geometry 兜底判错是因为
    无语义、机器在猜。真人工复核后替换同一 CSV 即可。
    """
    if (getattr(result, "feature_type", "") or "") == "IGNORED_LAYOUT":
        return None
    kinds = {getattr(e, "kind", "") for e in (getattr(result, "evidence", None) or [])}
    if kinds & SEMANTIC_HIT_KINDS:
        return {"IS_CORRECT": "1", "CORRECT_TYPE": "", "CORRECT_CODE": "",
                "NOTE": "heuristic:语义命中"}
    if kinds & GEOMETRY_FALLBACK_KINDS:
        return {"IS_CORRECT": "0", "CORRECT_TYPE": "", "CORRECT_CODE": "",
                "NOTE": "heuristic:几何兜底待人工定类型"}
    return {"IS_CORRECT": "2", "CORRECT_TYPE": "", "CORRECT_CODE": "",
            "NOTE": "heuristic:无明确证据"}


def apply_heuristic_labels(
    rows: List[Dict[str, str]],
    semantic_results: List[Any],
) -> List[Dict[str, str]]:
    """对未标注 CSV 的每行,按 HANDLE 找 result,填启发式 IS_CORRECT/CORRECT_*/NOTE。

    已有人工标签(IS_CORRECT 非空)的行不覆盖。
    """
    res_by_handle = {r.handle: r for r in semantic_results if getattr(r, "handle", None)}
    out: List[Dict[str, str]] = []
    for row in rows:
        r = dict(row)
        if (r.get("IS_CORRECT") or "").strip():
            out.append(r)
            continue
        result = res_by_handle.get(r.get("HANDLE", ""))
        if result is None:
            r["NOTE"] = (r.get("NOTE") or "") or "heuristic:handle 未命中"
            out.append(r)
            continue
        label = heuristic_label_row(result)
        if label is None:
            # IGNORED_LAYOUT 跳过(不计入):标记但不填 IS_CORRECT
            r["NOTE"] = "heuristic:IGNORED_LAYOUT 跳过"
            out.append(r)
            continue
        r["IS_CORRECT"] = label["IS_CORRECT"]
        r["CORRECT_TYPE"] = label["CORRECT_TYPE"]
        r["CORRECT_CODE"] = label["CORRECT_CODE"]
        r["NOTE"] = label["NOTE"]
        out.append(r)
    return out
