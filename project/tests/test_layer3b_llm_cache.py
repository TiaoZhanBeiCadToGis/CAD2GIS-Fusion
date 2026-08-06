# -*- coding: utf-8 -*-
"""test_layer3b_llm_cache.py — LLM 解析结果缓存(内存+磁盘)[移植队友签名缓存]

验证:
  - 命中:同 prim(同 prompt)调两次 enhance,call_llm 只调一次,结果一致
  - 未命中:不同 layer 的 prim,call_llm 调两次
  - 磁盘:新 LLMEngine 实例从磁盘命中,call_llm 不调
  - 降级不污染:call_llm 抛 LLMError 时缓存不写入
  - 禁用:cache_enabled=False 时无缓存行为,每次都调

用 monkeypatch 替换模块级 call_llm,绕开真实 API。
"""

import json
from pathlib import Path

import pytest
from shapely.geometry import Point

from cad2gis import llm_engine as llm_engine_mod
from cad2gis.llm_engine import LLMEngine, _signature
from cad2gis.models import CADPrimitive


# ── 工具:造 prim + mock call_llm + 隔离缓存 ────────────

def _make_prim(handle, layer, x=1, y=2):
    return CADPrimitive(
        handle=handle, entity_type="POINT", layer=layer,
        geometry=Point(float(x), float(y)), source_file="test.dxf",
    )


def _mock_call_factory(counter, payload):
    """返回一个替代 call_llm 的函数:计数 + 返回固定 JSON 文本"""
    def _fake(prompt, system_prompt, config, llm_engine=None):
        counter["n"] += 1
        return json.dumps(payload, ensure_ascii=False)
    return _fake


_VALID_PAYLOAD = {
    "type": "BOITE",
    "code": "4103011",
    "ext_code": 4103011,
    "confidence": 0.8,
    "reason": "mock",
}


@pytest.fixture
def isolated_config(app_config, tmp_path):
    """每个测试用独立 tmp_path 缓存文件,避免污染/命中 config/llm_cache.json。

    app_config 是 session 级共享,这里改写 _raw 的缓存路径并在用例后还原。
    """
    original_path = app_config._raw.get("llm_cache_path")
    original_enabled = app_config._raw.get("llm_cache_enabled")
    app_config._raw["llm_cache_path"] = str(tmp_path / "llm_cache.json")
    app_config._raw["llm_cache_enabled"] = True
    yield app_config
    if original_path is None:
        app_config._raw.pop("llm_cache_path", None)
    else:
        app_config._raw["llm_cache_path"] = original_path
    if original_enabled is None:
        app_config._raw.pop("llm_cache_enabled", None)
    else:
        app_config._raw["llm_cache_enabled"] = original_enabled


# ── 签名 ──────────────────────────────────────────────

class TestSignature:
    def test_same_prompt_same_sig(self):
        assert _signature("abc", "gpt-4") == _signature("abc", "gpt-4")

    def test_different_model_different_sig(self):
        assert _signature("abc", "gpt-4") != _signature("abc", "gpt-3.5")

    def test_different_prompt_different_sig(self):
        assert _signature("abc", "gpt-4") != _signature("xyz", "gpt-4")


# ── 内存缓存 ─────────────────────────────────────────

class TestMemoryCache:
    def test_hit_calls_llm_once(self, isolated_config, monkeypatch):
        """同 prim 调两次 enhance → call_llm 只调一次,结果一致"""
        eng = LLMEngine(isolated_config)
        counter = {"n": 0}
        monkeypatch.setattr(llm_engine_mod, "call_llm",
                            _mock_call_factory(counter, _VALID_PAYLOAD))
        prim = _make_prim("h1", "未知XYZ")
        r1 = eng.enhance(prim)
        r2 = eng.enhance(prim)
        assert counter["n"] == 1
        assert r1.standard_code == r2.standard_code == "4103011"

    def test_miss_different_prompts_calls_twice(self, isolated_config, monkeypatch):
        """不同 layer → 不同 prompt → call_llm 调两次"""
        eng = LLMEngine(isolated_config)
        counter = {"n": 0}
        monkeypatch.setattr(llm_engine_mod, "call_llm",
                            _mock_call_factory(counter, _VALID_PAYLOAD))
        eng.enhance(_make_prim("h1", "未知A"))
        eng.enhance(_make_prim("h2", "未知B"))
        assert counter["n"] == 2

    def test_disabled_no_caching(self, isolated_config, monkeypatch):
        """cache_enabled=False → 每次都调,无缓存"""
        isolated_config._raw["llm_cache_enabled"] = False
        eng = LLMEngine(isolated_config)
        counter = {"n": 0}
        monkeypatch.setattr(llm_engine_mod, "call_llm",
                            _mock_call_factory(counter, _VALID_PAYLOAD))
        prim = _make_prim("h1", "未知XYZ")
        eng.enhance(prim)
        eng.enhance(prim)
        assert counter["n"] == 2  # 未缓存,两次都调


# ── 磁盘持久化 ───────────────────────────────────────

class TestDiskCache:
    def test_persists_across_instances(self, isolated_config, monkeypatch):
        """新 LLMEngine 实例从磁盘命中,call_llm 不调"""
        cache_file = Path(isolated_config._raw["llm_cache_path"])
        counter = {"n": 0}
        monkeypatch.setattr(llm_engine_mod, "call_llm",
                            _mock_call_factory(counter, _VALID_PAYLOAD))
        # 第一进程:调用并写盘
        eng1 = LLMEngine(isolated_config)
        prim = _make_prim("h1", "未知XYZ")
        r1 = eng1.enhance(prim)
        assert counter["n"] == 1
        assert cache_file.exists()  # 已落盘
        # 第二进程:新实例从磁盘加载,应命中
        eng2 = LLMEngine(isolated_config)
        r2 = eng2.enhance(prim)
        assert counter["n"] == 1  # 仍为 1,未再调
        assert r2.standard_code == r1.standard_code

    def test_corrupt_cache_rebuilds_empty(self, isolated_config):
        """磁盘缓存损坏时重建为空,不抛错"""
        cache_file = Path(isolated_config._raw["llm_cache_path"])
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text("{ 不是合法 JSON", encoding="utf-8")
        eng = LLMEngine(isolated_config)  # 不抛
        assert eng._mem_cache == {}


# ── 降级不污染 ───────────────────────────────────────

class TestDegradation:
    def test_llm_error_not_cached(self, isolated_config, monkeypatch):
        """call_llm 抛 LLMError → 降级结果不写缓存,下次仍会调"""
        from cad2gis.exceptions import LLMError
        eng = LLMEngine(isolated_config)
        counter = {"n": 0}

        def _fail(prompt, system_prompt, config, llm_engine=None):
            counter["n"] += 1
            raise LLMError("mock fail")

        monkeypatch.setattr(llm_engine_mod, "call_llm", _fail)
        prim = _make_prim("h1", "未知XYZ")
        r1 = eng.enhance(prim)  # 降级,confidence=0
        r2 = eng.enhance(prim)  # 未命中缓存,再次调
        assert counter["n"] == 2  # 降级未缓存,两次都调
        assert r1.confidence == 0.0 and r2.confidence == 0.0
