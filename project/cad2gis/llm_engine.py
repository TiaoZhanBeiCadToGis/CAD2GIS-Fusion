# -*- coding: utf-8 -*-
"""
llm_engine.py — LLM 语义理解引擎（层3b，增强）

参照标准：
  [STD-15] 仅对低置信度样本触发 LLM（控制成本与推理时间）
  [STD-10] JSON 兜底（LLM 输入携带 XData/图块属性）
  [STD-02] 扩展码（LLM 输出含 ext_code）

输入：CADPrimitive（低置信度，规则引擎未确定）
输出：SemanticResult（source='LLM'）

调用 OpenAI 兼容 API（OPENAI_BASE_URL / OPENAI_API_KEY / OPENAI_MODEL）。
API 不可用时优雅降级，返回低置信度 SemanticResult，不阻塞流水线。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Dict, Optional

import yaml

from .exceptions import LLMError, LLMResponseParseError
from .models import CADPrimitive, Evidence, RuleMatch, SemanticResult

logger = logging.getLogger(__name__)

# 默认 prompt 模板文件
_DEFAULT_PROMPT_FILE = "llm_prompts.yaml"


def _signature(prompt: str, model: str) -> str:
    """LLM 调用签名:按 (model, prompt) sha256 哈希 [移植队友签名缓存]

    prompt 已含 layer/geom/xdata/block_attrs/standard_schema,同签名即同输入→结果可复用。
    纳入 model 避免换模型后命中旧缓存。
    """
    raw = f"{model}\x00{prompt}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# ──────────────────────────────────────────────────────────────
# Prompt 构建
# ──────────────────────────────────────────────────────────────

def build_llm_prompt(
    prim: CADPrimitive,
    standard_schema: str,
    prompt_template: Dict[str, Any],
    spatial_context: Optional[Dict[str, Any]] = None,
    legend_context: Optional[List[Dict[str, Any]]] = None,
) -> str:
    """填充 prompt 模板 [STD-15]

    Args:
        prim: 待识别图元
        standard_schema: 标准分类体系文本（供 LLM 选型参考）
        prompt_template: 从 llm_prompts.yaml 加载的 classification_prompt
        spatial_context: 可选的对象级空间上下文
        legend_context: 可选的图例设计师标注少样本（LegendDictionary.designer_labels）

    Returns:
        渲染后的 user 消息文本
    """
    tmpl = prompt_template.get("user_template", "")

    # 几何信息
    g = prim.geometry
    geom_type = prim.geometry_type_name if g else "Unknown"
    try:
        area = float(g.area) if g and g.geom_type in ("Polygon", "MultiPolygon") else 0.0
    except Exception:
        area = 0.0

    orientation = ""
    if prim.orientation is not None:
        orientation = f"{prim.orientation:.1f}°"

    xdata_str = json.dumps(prim.xdata or {}, ensure_ascii=False, default=str)
    block_attrs_str = json.dumps(prim.block_attrs or {}, ensure_ascii=False, default=str)
    color_str = f"{prim.color}" if prim.color is not None else "ByLayer"
    linetype_str = prim.linetype or "ByLayer"

    rendered = tmpl.format(
        geometry_type=geom_type,
        area=round(area, 2),
        layer=prim.layer,
        text_content=prim.text_content or "",
        xdata=xdata_str,
        block_attrs=block_attrs_str,
        orientation=orientation,
        color=color_str,
        linetype=linetype_str,
        standard_schema=standard_schema,
    )
    if spatial_context:
        rendered += (
            "\n\n【对象级空间上下文（只作为证据，不得忽略几何类型）】：\n"
            + json.dumps(spatial_context, ensure_ascii=False, default=str, sort_keys=True)
        )
    if legend_context:
        # A drawing-wide codebook can overflow small local model contexts and
        # cause them to echo the legend instead of answering about one object.
        legend_context = [row for row in legend_context if isinstance(row, dict)
                          and str(row.get("layer", "")).casefold() == prim.layer.casefold()][:6]
        rendered += (
            "\n\n【本图图纸图例（设计师标注，作为分类先验，仅当该图元所在图层出现时参考）】：\n"
            + json.dumps(legend_context, ensure_ascii=False, default=str, sort_keys=True)
        )
    return rendered


# ──────────────────────────────────────────────────────────────
# LLM 调用 [STD-15]
# ──────────────────────────────────────────────────────────────

def call_llm(
    prompt: str,
    system_prompt: str,
    config,
    llm_engine: Optional["LLMEngine"] = None,
) -> str:
    """调用 OpenAI 兼容 API [STD-15]

    Args:
        prompt: user 消息
        system_prompt: system 消息
        config: AppConfig（取 llm_model/llm_base_url/llm_api_key）
        llm_engine: LLMEngine 实例（复用 client）

    Returns:
        LLM 返回的文本

    Raises:
        LLMError: API 调用失败
    """
    if config.get("llm_provider") == "ollama":
        from .local_models import chat_json
        categories = [c for c in (config.get("standard_categories") or []) if isinstance(c, dict)]
        schema = {"type": "object", "additionalProperties": False,
            "required": ["type", "code", "ext_code", "confidence", "reason"],
            "properties": {
                "type": {"type": "string", "enum": ["未知", *[c["name"] for c in categories]]},
                "code": {"type": "string", "enum": ["", *[str(c["code"]) for c in categories]]},
                "ext_code": {"type": "integer", "enum": [0, 1, 2, 3, 4, 5, 7, 9]},
                "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                "reason": {"type": "string", "maxLength": 180}}}
        try:
            return chat_json(config.llm_model, system_prompt, prompt, schema=schema)
        except Exception as ex:
            raise LLMError(f"本地模型调用失败: {ex}") from ex

    api_key = config.llm_api_key
    base_url = config.llm_base_url
    model = config.llm_model

    if not api_key:
        raise LLMError("OPENAI_API_KEY 未配置，跳过 LLM 增强")

    try:
        from openai import OpenAI
    except ImportError as ex:
        raise LLMError(f"openai 包未安装: {ex}")

    try:
        client = OpenAI(api_key=api_key, base_url=base_url)
        resp = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": prompt},
            ],
            temperature=0.1,
            response_format={"type": "json_object"},
        )
        return resp.choices[0].message.content or ""
    except Exception as ex:
        raise LLMError(f"LLM 调用失败: {ex}")


# ──────────────────────────────────────────────────────────────
# 响应解析
# ──────────────────────────────────────────────────────────────

_JSON_BLOCK_RE = re.compile(r"\{[\s\S]*\}")


def parse_llm_response(response_text: str) -> Dict[str, Any]:
    """解析 LLM JSON 响应 + 校验 [STD-15]

    容错：响应可能带 ```json 代码块或额外文本，提取首个 JSON 对象。

    Returns:
        {"type", "code", "ext_code", "confidence", "reason"}

    Raises:
        LLMResponseParseError: 解析失败
    """
    if not response_text or not response_text.strip():
        raise LLMResponseParseError("LLM 响应为空")

    text = response_text.strip()
    # 去掉代码块标记
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```\s*$", "", text)

    # 直接解析
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        # fallback：提取首个 {...} 块
        m = _JSON_BLOCK_RE.search(text)
        if not m:
            raise LLMResponseParseError(f"无法提取JSON: {text[:200]}")
        try:
            obj = json.loads(m.group(0))
        except json.JSONDecodeError as ex:
            raise LLMResponseParseError(f"JSON解析失败: {ex}; 原文: {text[:200]}")

    # 校验必需字段
    for key in ("type", "code", "ext_code", "confidence"):
        if key not in obj:
            raise LLMResponseParseError(f"LLM响应缺字段 {key}: {obj}")

    # 数值规范化
    try:
        obj["ext_code"] = int(obj["ext_code"])
    except (ValueError, TypeError):
        obj["ext_code"] = 0
    try:
        obj["confidence"] = float(obj["confidence"])
    except (ValueError, TypeError):
        obj["confidence"] = 0.1
    obj["confidence"] = max(0.0, min(1.0, obj["confidence"]))

    return obj


# ──────────────────────────────────────────────────────────────
# 主引擎
# ──────────────────────────────────────────────────────────────

class LLMEngine:
    """LLM 语义增强引擎

    惰性加载 prompt 模板；API 不可用时 enhance() 优雅降级。
    """

    def __init__(self, config=None, prompt_path: Optional[str] = None):
        self.requests = self.cache_hits = self.failures = 0
        self.last_error = None
        self.config = config
        self.prompt_template = self._load_prompt_template(config, prompt_path)
        self.standard_schema = self._build_standard_schema(config)
        # ── LLM 缓存 [移植队友签名缓存] 内存+磁盘混合 ──
        self.cache_enabled = bool(getattr(config, "llm_cache_enabled", True)
                                  if config is not None else True)
        cache_path_str = (getattr(config, "llm_cache_path",
                                  "config/llm_cache.json")
                          if config is not None else "config/llm_cache.json")
        self.cache_path: Optional[Path] = Path(cache_path_str) if cache_path_str else None
        self._mem_cache: Dict[str, Dict[str, Any]] = {}
        if self.cache_enabled:
            self._mem_cache = self._load_disk_cache()

    def _load_disk_cache(self) -> Dict[str, Dict[str, Any]]:
        """从磁盘加载缓存 JSON;文件不存在/损坏返回空 dict(容错)。"""
        if not self.cache_path:
            return {}
        try:
            p = self.cache_path
            if not p.is_absolute():
                from .config import PROJECT_ROOT
                p = PROJECT_ROOT / p
            if not p.exists():
                return {}
            data = json.loads(p.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError) as ex:
            logger.debug("LLM 缓存加载失败,重建: %s", ex)
            return {}

    def _save_disk_cache(self) -> None:
        """原子写缓存到磁盘(写 .tmp 再 os.replace,避免并发/中断损坏)。"""
        if not self.cache_path:
            return
        try:
            p = self.cache_path
            if not p.is_absolute():
                from .config import PROJECT_ROOT
                p = PROJECT_ROOT / p
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(p.suffix + ".tmp")
            tmp.write_text(
                json.dumps(self._mem_cache, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            os.replace(tmp, p)
        except OSError as ex:
            logger.debug("LLM 缓存写入失败(忽略,仅内存层生效): %s", ex)

    @staticmethod
    def _load_prompt_template(config, prompt_path: Optional[str]) -> Dict[str, Any]:
        """加载 llm_prompts.yaml 的 classification_prompt"""
        path = prompt_path
        if path is None:
            from .config import CONFIG_DIR
            path = str(CONFIG_DIR / _DEFAULT_PROMPT_FILE)
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
            return data.get("classification_prompt", {})
        except Exception as ex:
            logger.warning("加载 LLM prompt 模板失败: %s", ex)
            return {}

    @staticmethod
    def _build_standard_schema(config) -> str:
        """从 config.standard_categories 构建标准分类体系文本"""
        from .field_evidence import BUSINESS_LAYER_BY_CODE
        cats = []
        if config is not None:
            raw = config.get("standard_categories") or []
            for c in raw:
                if isinstance(c, dict):
                    cats.append(
                        f"  - 编码{c.get('code','')} {c.get('name','')} "
                        f"ext={c.get('ext_code','')} 几何={c.get('geometry','')} "
                        f"业务图层={BUSINESS_LAYER_BY_CODE.get(str(c.get('code')), '未分类/参考')}"
                    )
        if not cats:
            cats.append("  - （标准分类体系未配置，仅作参考）")
        return "\n".join(cats)

    def build_prompt(
        self,
        prim: CADPrimitive,
        spatial_context: Optional[Dict[str, Any]] = None,
        legend_context: Optional[List[Dict[str, Any]]] = None,
    ) -> str:
        """构建 LLM 输入 prompt"""
        return build_llm_prompt(
            prim,
            self.standard_schema,
            self.prompt_template,
            spatial_context=spatial_context,
            legend_context=legend_context,
        )

    @property
    def system_prompt(self) -> str:
        return self.prompt_template.get("system", "")

    def call(
        self,
        prim: CADPrimitive,
        spatial_context: Optional[Dict[str, Any]] = None,
        legend_context: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """构建prompt→调用→解析,返回结构化结果(带签名缓存)[移植队友签名缓存]

        缓存命中(同 model+prompt)直接复用解析结果,不调 API;
        未命中则调用并缓存。LLMError 路径不写缓存(降级结果不污染)。
        """
        prompt = self.build_prompt(prim, spatial_context=spatial_context,
                                   legend_context=legend_context)
        sig: Optional[str] = None
        if self.cache_enabled:
            model = getattr(self.config, "llm_model", "") if self.config else ""
            sig = _signature(json.dumps([self.system_prompt, prompt, self.config.get("llm_model_digest", "")],
                                        ensure_ascii=False), model)
            cached = self._mem_cache.get(sig)
            if cached is not None:
                self.cache_hits += 1
                return cached  # 命中,复用解析结果
        self.requests += 1
        raw = call_llm(prompt, self.system_prompt, self.config, self)
        obj = parse_llm_response(raw)
        if self.config.get("llm_provider") == "ollama" and obj["code"]:
            definitions = {str(c["code"]): c for c in self.config.get("standard_categories") or []}
            category = definitions.get(str(obj["code"]))
            if category is None or category["name"] != obj["type"]:
                raise LLMResponseParseError("模型输出的编码与类别名称不一致，已拒绝该建议")
        if self.cache_enabled and sig is not None:
            self._mem_cache[sig] = obj
            self._save_disk_cache()  # 增量持久化
        return obj

    def enhance(
        self,
        prim: CADPrimitive,
        rule_match: Optional[RuleMatch] = None,
        spatial_context: Optional[Dict[str, Any]] = None,
        legend_context: Optional[List[Dict[str, Any]]] = None,
    ) -> SemanticResult:
        """主入口：对低置信度图元调用 LLM 增强 [STD-15]

        API 不可用时降级返回 source='LLM' 的低置信度结果（不抛错，由 mapper 决定是否 review）。
        """
        try:
            obj = self.call(prim, spatial_context=spatial_context,
                            legend_context=legend_context)
            res = SemanticResult(
                handle=prim.handle,
                feature_type=obj.get("type", "未知") or "未知",
                standard_code=obj.get("code", "") or "",
                ext_code=int(obj.get("ext_code", 0) or 0),
                confidence=float(obj.get("confidence", 0.1)),
                source="LLM",
                llm_hint=obj.get("reason", ""),
                review_required=float(obj.get("confidence", 0.1))
                < float(getattr(self.config, "confidence_threshold", 0.6)
                        if self.config else 0.6),
            )
            res.evidence.append(
                Evidence("llm_inference", obj, "llm", (prim.handle,))
            )
            return res
        except LLMError as ex:
            self.failures += 1
            self.last_error = str(ex)
            logger.debug("LLM 增强跳过 handle=%s: %s", prim.handle, ex)
            return SemanticResult(
                handle=prim.handle,
                feature_type="未知",
                standard_code="",
                confidence=0.0,
                source="LLM",
                llm_hint=f"LLM不可用: {ex}",
                review_required=True,
            )
