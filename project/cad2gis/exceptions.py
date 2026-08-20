# -*- coding: utf-8 -*-
"""
exceptions.py — CAD2GIS 自定义异常层次

参照标准：[STD-24] 错误处理使用自定义异常

异常层次设计：
  CAD2GISError
  ├── ParseError          — 输入解析失败
  │   ├── DWGConvertError — DWG→DXF转换失败
  │   └── DXFReadError    — DXF读取失败
  ├── PreprocessError     — 预处理失败
  ├── MappingError        — 语义映射失败
  │   ├── RuleMatchError  — 规则匹配失败
  │   └── LLMError        — LLM调用失败
  ├── OutputError         — 输出写入失败
  └── ConfigError         — 配置加载失败
"""

from __future__ import annotations


class CAD2GISError(Exception):
    """CAD2GIS 项目所有异常的基类"""

    def __init__(self, message: str, handle: str = "", source_file: str = ""):
        self.handle = handle
        self.source_file = source_file
        super().__init__(message)


# ── 输入解析异常 ──

class ParseError(CAD2GISError):
    """输入解析阶段异常"""


class DWGConvertError(ParseError):
    """DWG→DXF转换失败"""


class DXFReadError(ParseError):
    """DXF文件读取失败"""


# ── 预处理异常 ──

class PreprocessError(CAD2GISError):
    """预处理阶段异常"""


# ── 语义映射异常 ──

class MappingError(CAD2GISError):
    """语义映射阶段异常"""


class RuleMatchError(MappingError):
    """规则匹配失败（无可匹配规则）"""


class LLMError(MappingError):
    """LLM调用失败"""


class LLMResponseParseError(LLMError):
    """LLM响应解析失败"""


# ── 输出异常 ──

class OutputError(CAD2GISError):
    """输出写入阶段异常"""


# ── 配置异常 ──

class ConfigError(CAD2GISError):
    """配置加载阶段异常"""


class ProjectProfileError(ConfigError):
    """项目字段回填模板或 CODE 清单不合法。"""
