# -*- coding: utf-8 -*-
"""test_active_learning.py — 主动学习闭环

样例输入：手构 SemanticResult 列表 + feedback correction + tmp_path 拷贝的真配置
期望输出：
  - select：低置信/review_required 入选，按 confidence 升序，limit 截断
  - feedback：生成 layer/text/geometry 规则建议，写 JSONL 日志
  - update：apply=False dry_run 不写盘；apply=True 在拷贝配置上写入+去重
"""

import json
import shutil


from cad2gis.config import CONFIG_DIR
from cad2gis.active_learning import ActiveLearner
from cad2gis.models import CADPrimitive, SemanticResult
from shapely.geometry import Point


def _sem(handle, conf, review=False):
    return SemanticResult(handle=handle, feature_type="x", standard_code="1",
                          confidence=conf, review_required=review, source="RULE")


def _sample(layer="未知层XYZ", geom="Point", text=""):
    return {"handle": "h1", "layer": layer, "geometry_type": geom,
            "text_content": text, "feature_type": "x", "standard_code": "",
            "confidence": 0.3, "source": "RULE", "review_required": True,
            "llm_hint": None, "conflict_hint": None}


# ── select ───────────────────────────────────────────

class TestSelect:
    def test_low_confidence_first_ascending(self):
        results = [_sem("h1", 0.3, review=True),
                   _sem("h2", 0.5, review=True),
                   _sem("h3", 0.9, review=False)]
        learner = ActiveLearner(threshold=0.6)
        samples = learner.select(results)
        confs = [s["confidence"] for s in samples]
        assert confs == [0.3, 0.5]  # h3 0.9>0.6 且非 review → 不入选
        assert all(c < 0.6 for c in confs)

    def test_limit_truncates(self):
        # 口径改动 #51:select 只按 review_required 筛选,confidence 仅排序
        results = [_sem("h1", 0.3, review=True),
                   _sem("h2", 0.4, review=True),
                   _sem("h3", 0.5, review=True)]
        learner = ActiveLearner(threshold=0.6)
        samples = learner.select(results, limit=2)
        assert len(samples) == 2
        assert samples[0]["confidence"] == 0.3  # 最低优先

    def test_supplements_from_primitives(self):
        """传 primitives_by_handle 补 layer/geometry_type/text_content"""
        results = [_sem("h1", 0.3, review=True)]
        prims = {"h1": CADPrimitive(handle="h1", entity_type="POINT",
                                    layer="IMB", geometry=Point(1, 2),
                                    text_content="楼宇")}
        learner = ActiveLearner(threshold=0.6)
        samples = learner.select(results, primitives_by_handle=prims)
        assert samples[0]["layer"] == "IMB"
        assert samples[0]["geometry_type"] == "Point"
        assert samples[0]["text_content"] == "楼宇"


# ── feedback ─────────────────────────────────────────

class TestFeedback:
    def test_layer_rule(self, tmp_path):
        learner = ActiveLearner(
            threshold=0.6, feedback_log=str(tmp_path / "feedback.jsonl")
        )
        corr = {"correct_standard_code": "4101011",
                "correct_feature_type": "楼宇", "correct_ext_code": 1,
                "rule_type": "layer"}
        s = learner.feedback(_sample(layer="未知层XYZ", geom="Point"), corr)
        assert s["rule_type"] == "layer"
        assert s["rule"]["source_layer"] == "未知层XYZ"
        assert s["rule"]["target_code"] == "4101011"
        assert s["rule"]["category_type"] == "thing"  # Point→thing

    def test_text_rule(self, tmp_path):
        learner = ActiveLearner(
            threshold=0.6, feedback_log=str(tmp_path / "feedback.jsonl")
        )
        corr = {"correct_standard_code": "4102011",
                "correct_feature_type": "基站", "correct_ext_code": 1,
                "rule_type": "text"}
        s = learner.feedback(_sample(text="基站设备"), corr)
        assert s["rule_type"] == "text"
        assert s["rule"]["pattern"] == "基站设备"

    def test_geometry_rule(self, tmp_path):
        learner = ActiveLearner(
            threshold=0.6, feedback_log=str(tmp_path / "feedback.jsonl")
        )
        corr = {"correct_standard_code": "4303013",
                "correct_feature_type": "机房", "correct_ext_code": 7,
                "rule_type": "geometry"}
        s = learner.feedback(_sample(geom="Polygon"), corr)
        assert s["rule_type"] == "geometry"
        assert s["rule"]["geometry_type"] == "Polygon"

    def test_writes_feedback_log(self, tmp_path):
        log = tmp_path / "feedback.jsonl"
        learner = ActiveLearner(threshold=0.6, feedback_log=str(log))
        learner.feedback(_sample(), {"correct_standard_code": "4101011",
                                     "rule_type": "layer"})
        assert log.exists()
        lines = log.read_text(encoding="utf-8").strip().split("\n")
        assert len(lines) == 1
        assert json.loads(lines[0])["rule_type"] == "layer"


# ── update（dry_run / apply / 去重）──────────────────

class TestUpdate:
    def _setup(self, tmp_path):
        """拷贝真配置到 tmp_path，返回 (log, lm_csv, rules_json)"""
        log = tmp_path / "feedback.jsonl"
        lm = tmp_path / "layer_mapping.csv"
        shutil.copy(CONFIG_DIR / "layer_mapping.csv", lm)
        rules = tmp_path / "default_rules.json"
        shutil.copy(CONFIG_DIR / "default_rules.json", rules)
        learner = ActiveLearner(threshold=0.6, feedback_log=str(log))
        learner.feedback(_sample(layer="全新图层ABC", geom="Point"),
                         {"correct_standard_code": "4101011",
                          "correct_feature_type": "楼宇", "correct_ext_code": 1,
                          "rule_type": "layer"})
        return learner, lm, rules

    def test_dry_run_does_not_write(self, tmp_path):
        learner, lm, rules = self._setup(tmp_path)
        before = lm.read_text(encoding="utf-8")
        result = learner.update(layer_mapping_path=str(lm),
                                rules_json_path=str(rules), apply=False)
        assert result["apply"] is False
        assert lm.read_text(encoding="utf-8") == before  # 文件不变

    def test_apply_writes_layer_rule(self, tmp_path):
        learner, lm, rules = self._setup(tmp_path)
        result = learner.update(layer_mapping_path=str(lm),
                                rules_json_path=str(rules), apply=True)
        assert result["apply"] is True
        assert result["applied"]["layer"] >= 1
        assert "全新图层ABC" in lm.read_text(encoding="utf-8")

    def test_apply_dedup_skips_existing(self, tmp_path):
        """同一 source_layer+geometry_type 已存在 → 不重复写"""
        log = tmp_path / "feedback.jsonl"
        lm = tmp_path / "layer_mapping.csv"
        shutil.copy(CONFIG_DIR / "layer_mapping.csv", lm)
        rules = tmp_path / "default_rules.json"
        shutil.copy(CONFIG_DIR / "default_rules.json", rules)
        learner = ActiveLearner(threshold=0.6, feedback_log=str(log))
        # IMB/Point 已存在于 layer_mapping.csv → 应跳过
        learner.feedback(_sample(layer="IMB", geom="Point"),
                         {"correct_standard_code": "4101011", "rule_type": "layer"})
        before_lines = len(lm.read_text(encoding="utf-8").strip().split("\n"))
        result = learner.update(layer_mapping_path=str(lm),
                                rules_json_path=str(rules), apply=True)
        after_lines = len(lm.read_text(encoding="utf-8").strip().split("\n"))
        assert after_lines == before_lines  # 去重，未新增
