# -*- coding: utf-8 -*-
"""test_inspection.py — 抽检闭环消费侧

样例输入:手构 inspection CSV rows + SemanticResult + tmp_path 拷贝的真配置
期望输出:
  - row_correctness: CORRECT_TYPE 同义匹配/扩展码容忍/IS_CORRECT=2 排除/无标签 None
  - build_name_to_code: 多源合并,站点↔基站 同映 4102011
  - compute_accuracy: 三批 + Wilson + NOTE 根因聚类,不确定行排除出分母
  - errors_to_corrections: layer/text/geometry 决策 + name_to_code 补全 + 缺 code 跳过
  - apply_corrections: dry_run 不写盘,apply 在 tmp 副本写入+去重
  - heuristic_label_row: exact_layer→1 / geometry_pattern→0 / IGNORED_LAYOUT→None
  - recompute_against_labels: 重跑后 handle 锚定复算,改对的翻 0→1
"""

import json
import shutil

import pytest

from cad2gis.config import CONFIG_DIR, AppConfig
from cad2gis.inspection import (
    _code_match,
    apply_corrections,
    apply_heuristic_labels,
    build_name_to_code,
    compute_accuracy,
    errors_to_corrections,
    heuristic_label_row,
    is_labeled,
    load_inspection_csv,
    recompute_against_labels,
    row_correctness,
    wilson_interval,
)
from cad2gis.models import Evidence, SemanticResult


@pytest.fixture(scope="module")
def n2c():
    return build_name_to_code(AppConfig().load())


def _row(**kw):
    base = {
        "BATCH": "auto", "HANDLE": "h1", "FEATURE_TYPE": "光缆",
        "STANDARD_CODE": "4203011", "CONFIDENCE": "0.8", "SOURCE": "RULE",
        "LAYER": "CABLE", "GEOMETRY_TYPE": "LineString", "TEXT_CONTENT": "",
        "INSTANCE_CODE": "", "CONFLICT_HINT": "", "LLM_HINT": "", "EVIDENCE": "",
        "IS_CORRECT": "", "CORRECT_TYPE": "", "CORRECT_CODE": "", "NOTE": "",
    }
    base.update(kw)
    return base


# ── wilson ───────────────────────────────────────────

class TestWilson:
    def test_zero_n(self):
        assert wilson_interval(0, 0) == (0.0, 0.0)

    def test_all_correct(self):
        lo, hi = wilson_interval(10, 10)
        assert hi == 1.0
        assert lo < 1.0  # 小样本下界仍 <1(Wilson 收缩)

    def test_all_wrong(self):
        lo, hi = wilson_interval(0, 10)
        assert lo == 0.0
        assert hi > 0.0

    def test_monotone(self):
        # 同 n,对数越多下界越高
        assert wilson_interval(3, 10)[0] < wilson_interval(8, 10)[0]


# ── _code_match ──────────────────────────────────────

class TestCodeMatch:
    def test_equal(self):
        assert _code_match("4102011", "4102011") is True

    def test_ext_code_tolerance(self):
        # 前6位分类码相同,第7位扩展码不同 → 容忍
        assert _code_match("4102011", "4102017") is True

    def test_mismatch(self):
        assert _code_match("4102011", "4103011") is False

    def test_empty(self):
        assert _code_match("", "4102011") is False
        assert _code_match("4102011", "") is False

    def test_short_prefix(self):
        # 人工只填6位分类码
        assert _code_match("4102011", "410201") is True


# ── build_name_to_code ───────────────────────────────

class TestNameToCode:
    def test_standard_categories(self, n2c):
        assert n2c["站点"] == "4102011"
        assert n2c["机房"] == "4303013"
        assert n2c["光缆"] == "4203011"

    def test_alias_from_rules(self, n2c):
        # "基站" 来自 default_rules text_patterns,"站点" 来自 standard_categories
        # 同义不同名,都映到 4102011
        assert n2c["基站"] == "4102011"
        assert n2c["光交箱"] == "4103011"

    def test_standard_overrides_rules(self, n2c):
        # standard_categories 是权威源,同名冲突时覆盖规则表
        assert n2c["机房"] == "4303013"


# ── row_correctness ──────────────────────────────────

class TestRowCorrectness:
    def test_correct_code_match(self, n2c):
        assert row_correctness(_row(STANDARD_CODE="4102011",
                                    CORRECT_CODE="4102011"), n2c) is True

    def test_correct_code_ext_tolerance(self, n2c):
        assert row_correctness(_row(STANDARD_CODE="4102011",
                                    CORRECT_CODE="4102017"), n2c) is True

    def test_correct_code_mismatch(self, n2c):
        assert row_correctness(_row(STANDARD_CODE="4102011",
                                    CORRECT_CODE="4103011"), n2c) is False

    def test_correct_type_synonym(self, n2c):
        # 系统给"站点"(4102011),人工填正确类型"基站"——同义应判对
        assert row_correctness(_row(FEATURE_TYPE="站点", STANDARD_CODE="4102011",
                                    CORRECT_TYPE="基站"), n2c) is True

    def test_correct_type_wrong(self, n2c):
        assert row_correctness(_row(FEATURE_TYPE="光缆", STANDARD_CODE="4203011",
                                    CORRECT_TYPE="机房"), n2c) is False

    def test_is_correct_explicit(self, n2c):
        assert row_correctness(_row(IS_CORRECT="1"), n2c) is True
        assert row_correctness(_row(IS_CORRECT="0"), n2c) is False

    def test_uncertain_excluded(self, n2c):
        assert row_correctness(_row(IS_CORRECT="2"), n2c) is None

    def test_no_label(self, n2c):
        assert row_correctness(_row(), n2c) is None

    def test_correct_type_unknown_name_fallback_string(self, n2c):
        # CORRECT_TYPE 查不到 code → 退化字符串比
        assert row_correctness(_row(FEATURE_TYPE="光缆",
                                    CORRECT_TYPE="光缆"), n2c) is True
        assert row_correctness(_row(FEATURE_TYPE="光缆",
                                    CORRECT_TYPE="机房"), n2c) is False


# ── is_labeled ───────────────────────────────────────

class TestIsLabeled:
    def test_explicit(self):
        assert is_labeled(_row(IS_CORRECT="1")) is True
        assert is_labeled(_row(IS_CORRECT="0")) is True

    def test_correct_type(self):
        assert is_labeled(_row(CORRECT_TYPE="机房")) is True

    def test_uncertain_or_empty(self):
        assert is_labeled(_row(IS_CORRECT="2")) is False
        assert is_labeled(_row()) is False


# ── compute_accuracy ─────────────────────────────────

class TestComputeAccuracy:
    def test_batches_and_exclusion(self, n2c):
        rows = [
            _row(BATCH="auto", STANDARD_CODE="4203011", IS_CORRECT="1"),
            _row(BATCH="auto", STANDARD_CODE="4202012", IS_CORRECT="0",
                 NOTE="几何兜底"),
            _row(BATCH="review", STANDARD_CODE="4303013", IS_CORRECT="1"),
            _row(BATCH="auto", IS_CORRECT="2"),      # 不确定,排除
            _row(BATCH="auto"),                       # 无标签,排除
        ]
        acc = compute_accuracy(rows, n2c)
        # labeled = 前3条
        assert acc["overall"]["total"] == 3
        assert acc["overall"]["correct"] == 2
        assert acc["overall"]["rate"] == round(2 / 3, 4)
        assert acc["auto"]["total"] == 2
        assert acc["auto"]["correct"] == 1
        assert acc["review"]["total"] == 1
        assert acc["review"]["correct"] == 1
        # Wilson 区间在 [0,1] 内
        assert 0.0 <= acc["overall"]["ci_low"] <= acc["overall"]["rate"]
        assert acc["overall"]["rate"] <= acc["overall"]["ci_high"] <= 1.0

    def test_error_causes_clustered(self, n2c):
        rows = [
            _row(STANDARD_CODE="4202012", IS_CORRECT="0", NOTE="几何兜底"),
            _row(STANDARD_CODE="4202012", IS_CORRECT="0", NOTE="几何兜底"),
            _row(STANDARD_CODE="4103011", IS_CORRECT="0", NOTE="缺CODE"),
            _row(STANDARD_CODE="4203011", IS_CORRECT="1"),
        ]
        acc = compute_accuracy(rows, n2c)
        assert acc["error_causes"]["几何兜底"] == 2
        assert acc["error_causes"]["缺CODE"] == 1

    def test_by_feature_type(self, n2c):
        rows = [
            _row(FEATURE_TYPE="光缆", STANDARD_CODE="4203011", IS_CORRECT="1"),
            _row(FEATURE_TYPE="机房", STANDARD_CODE="4303013", IS_CORRECT="1"),
            _row(FEATURE_TYPE="光缆", STANDARD_CODE="4202012", IS_CORRECT="0"),
        ]
        acc = compute_accuracy(rows, n2c)
        assert "光缆" in acc["by_feature_type"]
        assert acc["by_feature_type"]["光缆"]["total"] == 2
        assert acc["by_feature_type"]["机房"]["correct"] == 1


# ── errors_to_corrections ────────────────────────────

class TestErrorsToCorrections:
    def test_layer_rule(self, n2c):
        rows = [_row(LAYER="全新层XYZ", GEOMETRY_TYPE="Polygon",
                     STANDARD_CODE="4202012", IS_CORRECT="0",
                     CORRECT_TYPE="机房")]
        corr, skipped = errors_to_corrections(rows, n2c)
        assert skipped == 0
        assert len(corr) == 1
        sample, correction = corr[0]
        assert correction["rule_type"] == "layer"
        assert correction["correct_standard_code"] == "4303013"
        assert correction["correct_ext_code"] == 7  # Polygon→POLYGON
        assert sample["layer"] == "全新层XYZ"

    def test_text_rule_when_no_layer(self, n2c):
        rows = [_row(LAYER="", TEXT_CONTENT="基站设备",
                     GEOMETRY_TYPE="Point", STANDARD_CODE="4101000",
                     IS_CORRECT="0", CORRECT_TYPE="站点")]
        corr, skipped = errors_to_corrections(rows, n2c)
        assert len(corr) == 1
        assert corr[0][1]["rule_type"] == "text"
        assert corr[0][1]["correct_standard_code"] == "4102011"

    def test_geometry_rule_when_no_layer_no_text(self, n2c):
        rows = [_row(LAYER="", TEXT_CONTENT="", GEOMETRY_TYPE="Point",
                     STANDARD_CODE="4101000", IS_CORRECT="0",
                     CORRECT_TYPE="站点")]
        corr, skipped = errors_to_corrections(rows, n2c)
        assert len(corr) == 1
        assert corr[0][1]["rule_type"] == "geometry"

    def test_correct_code_used_over_type(self, n2c):
        rows = [_row(LAYER="X", STANDARD_CODE="4202012", IS_CORRECT="0",
                     CORRECT_TYPE="机房", CORRECT_CODE="4303013")]
        corr, _ = errors_to_corrections(rows, n2c)
        assert corr[0][1]["correct_standard_code"] == "4303013"

    def test_skip_when_no_code(self, n2c):
        # CORRECT_TYPE 查不到 code 且无 CORRECT_CODE → 跳过
        rows = [_row(LAYER="X", STANDARD_CODE="4202012", IS_CORRECT="0",
                     CORRECT_TYPE="不存在的类型名")]
        corr, skipped = errors_to_corrections(rows, n2c)
        assert len(corr) == 0
        assert skipped == 1

    def test_correct_row_not_picked(self, n2c):
        rows = [_row(STANDARD_CODE="4203011", IS_CORRECT="1")]
        corr, _ = errors_to_corrections(rows, n2c)
        assert len(corr) == 0


# ── apply_corrections ────────────────────────────────

class TestApplyCorrections:
    def _setup(self, tmp_path):
        log = tmp_path / "feedback.jsonl"
        lm = tmp_path / "layer_mapping.csv"
        shutil.copy(CONFIG_DIR / "layer_mapping.csv", lm)
        rules = tmp_path / "default_rules.json"
        shutil.copy(CONFIG_DIR / "default_rules.json", rules)
        rows = [_row(HANDLE="h1", LAYER="全新层XYZ", GEOMETRY_TYPE="Polygon",
                     STANDARD_CODE="4202012", IS_CORRECT="0",
                     CORRECT_TYPE="机房")]
        corr, _ = errors_to_corrections(rows, build_name_to_code(AppConfig().load()))
        return corr, log, lm, rules

    def test_dry_run_no_write(self, tmp_path):
        corr, log, lm, rules = self._setup(tmp_path)
        before = lm.read_text(encoding="utf-8")
        res = apply_corrections(corr, str(log), str(lm), str(rules), apply=False)
        assert res["apply"] is False
        assert lm.read_text(encoding="utf-8") == before

    def test_apply_writes_layer_rule(self, tmp_path):
        corr, log, lm, rules = self._setup(tmp_path)
        res = apply_corrections(corr, str(log), str(lm), str(rules), apply=True)
        assert res["apply"] is True
        assert res["applied"]["layer"] >= 1
        assert "全新层XYZ" in lm.read_text(encoding="utf-8")

    def test_apply_dedup_skips_existing(self, tmp_path):
        # IMB/Point 已存在 → 不重复写
        log = tmp_path / "feedback.jsonl"
        lm = tmp_path / "layer_mapping.csv"
        shutil.copy(CONFIG_DIR / "layer_mapping.csv", lm)
        rules = tmp_path / "default_rules.json"
        shutil.copy(CONFIG_DIR / "default_rules.json", rules)
        rows = [_row(HANDLE="h1", LAYER="IMB", GEOMETRY_TYPE="Point",
                     STANDARD_CODE="4202012", IS_CORRECT="0",
                     CORRECT_TYPE="楼宇")]
        corr, _ = errors_to_corrections(rows, build_name_to_code(AppConfig().load()))
        before = len(lm.read_text(encoding="utf-8").strip().split("\n"))
        apply_corrections(corr, str(log), str(lm), str(rules), apply=True)
        after = len(lm.read_text(encoding="utf-8").strip().split("\n"))
        assert after == before  # 去重,未新增


# ── heuristic_label_row ──────────────────────────────

class TestHeuristicLabel:
    def test_semantic_hit_correct(self):
        r = SemanticResult(handle="h1", feature_type="光缆", standard_code="4203011",
                           evidence=[Evidence(kind="exact_layer")])
        label = heuristic_label_row(r)
        assert label["IS_CORRECT"] == "1"

    def test_geometry_fallback_wrong(self):
        r = SemanticResult(handle="h1", feature_type="未分类线", standard_code="4202012",
                           evidence=[Evidence(kind="geometry_pattern")])
        label = heuristic_label_row(r)
        assert label["IS_CORRECT"] == "0"
        assert label["CORRECT_TYPE"] == ""  # 不替人猜类型

    def test_ignored_layout_skipped(self):
        r = SemanticResult(handle="h1", feature_type="IGNORED_LAYOUT",
                           standard_code="", evidence=[])
        assert heuristic_label_row(r) is None

    def test_no_evidence_uncertain(self):
        r = SemanticResult(handle="h1", feature_type="x", standard_code="1",
                           evidence=[])
        label = heuristic_label_row(r)
        assert label["IS_CORRECT"] == "2"

    def test_apply_heuristic_skips_human_labeled(self, n2c):
        rows = [_row(HANDLE="h1", IS_CORRECT="1"),
                _row(HANDLE="h2", IS_CORRECT="")]
        results = [
            SemanticResult(handle="h2", feature_type="光缆", standard_code="4203011",
                           evidence=[Evidence(kind="exact_layer")]),
        ]
        out = apply_heuristic_labels(rows, results)
        assert out[0]["IS_CORRECT"] == "1"  # 人工标签不覆盖
        assert out[1]["IS_CORRECT"] == "1"  # 启发式填


# ── recompute_against_labels ─────────────────────────

class TestRecompute:
    def test_rerun_flips_wrong_to_right(self, n2c):
        # 原标注:系统错判为光缆(4203011),人工填正确是机房(4303013)→ 错
        labels = {"h1": _row(HANDLE="h1", BATCH="auto",
                             FEATURE_TYPE="光缆", STANDARD_CODE="4203011",
                             IS_CORRECT="0", CORRECT_CODE="4303013")}
        before = compute_accuracy(list(labels.values()), n2c)
        assert before["overall"]["correct"] == 0
        # 重跑后系统改对:机房 4303013
        new_results = [SemanticResult(handle="h1", feature_type="机房",
                                      standard_code="4303013")]
        after = recompute_against_labels(new_results, labels, n2c)
        assert after["overall"]["correct"] == 1
        assert after["overall"]["rate"] == 1.0
        assert after["handles_missing_in_rerun"] == 0

    def test_missing_handle_counted(self, n2c):
        labels = {"h1": _row(HANDLE="h1", IS_CORRECT="1")}
        after = recompute_against_labels([], labels, n2c)
        assert after["overall"]["total"] == 0
        assert after["handles_missing_in_rerun"] == 1


# ── load_inspection_csv roundtrip ────────────────────

class TestCSVIO:
    def test_load_utf8_sig(self, tmp_path):
        csv_path = tmp_path / "s.csv"
        with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
            f.write("HANDLE,FEATURE_TYPE,IS_CORRECT\n")
            f.write("h1,光缆,1\n")
        rows = load_inspection_csv(csv_path)
        assert rows[0]["FEATURE_TYPE"] == "光缆"
        assert rows[0]["IS_CORRECT"] == "1"
