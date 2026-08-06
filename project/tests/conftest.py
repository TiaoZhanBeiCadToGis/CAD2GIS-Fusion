# -*- coding: utf-8 -*-
"""
conftest.py — CAD2GIS 测试共享 fixtures

提供：
  - app_config       真加载 config/ 的 AppConfig（session 级，只读不污染）
  - make_point/line/polygon/text  CADPrimitive 工厂（返回函数对象）
  - small_dxf        ezdxf 动态生成的小 DXF（层1 与端到端测试输入）

设计要点：
  - 小 DXF 不入库（.gitignore 忽略 *.dxf），每次动态生成到 tmp_path
  - 工厂造内存 CADPrimitive，绕开 DXF，供层2/3/5/6 单元测试精确控制输入
  - 坐标用 50万,300万 量级（模拟投影米坐标）。默认透传不转换；
    测试需转 WGS84 时显式设 source_epsg=4547 + target_epsg=4326
"""

from __future__ import annotations

import pytest
import ezdxf
from shapely.geometry import LineString, Point, Polygon

from cad2gis.config import AppConfig
from cad2gis.models import CADPrimitive
from cad2gis.utils import compute_line_orientation


# ── 配置 ──────────────────────────────────────────────

@pytest.fixture(scope="session")
def app_config() -> AppConfig:
    """真加载 config/ 的 AppConfig（只读使用，测试不得修改其 _raw）"""
    return AppConfig().load()


# ── CADPrimitive 工厂 ────────────────────────────────

@pytest.fixture
def make_point():
    """造 Point 几何的 CADPrimitive"""
    def _make(handle, layer, x, y, *, entity_type="POINT",
              source_file="test.dxf", color=None, linetype=None, **kw):
        return CADPrimitive(
            handle=handle, entity_type=entity_type, layer=layer,
            geometry=Point(float(x), float(y)),
            source_file=source_file, color=color, linetype=linetype, **kw,
        )
    return _make


@pytest.fixture
def make_line():
    """造 LineString 几何的 CADPrimitive（coords 为 [(x,y),...]）"""
    def _make(handle, layer, coords, *, closed=False,
              entity_type="LWPOLYLINE", source_file="test.dxf", **kw):
        geom = LineString([(float(x), float(y)) for x, y in coords])
        orient = None
        if len(coords) >= 2:
            orient = compute_line_orientation(
                coords[0][0], coords[0][1], coords[1][0], coords[1][1])
        return CADPrimitive(
            handle=handle, entity_type=entity_type, layer=layer,
            geometry=geom, is_closed=closed, orientation=orient,
            source_file=source_file, **kw,
        )
    return _make


@pytest.fixture
def make_polygon():
    """造 Polygon 几何的 CADPrimitive（shell 为外环坐标序列）"""
    def _make(handle, layer, shell, *, holes=None,
              entity_type="HATCH", source_file="test.dxf", **kw):
        geom = Polygon([(float(x), float(y)) for x, y in shell],
                       [[(float(x), float(y)) for x, y in h] for h in (holes or [])])
        return CADPrimitive(
            handle=handle, entity_type=entity_type, layer=layer,
            geometry=geom, is_closed=True,
            source_file=source_file, **kw,
        )
    return _make


@pytest.fixture
def make_text():
    """造 TEXT 标注的 CADPrimitive（geometry 为插入点 Point）"""
    def _make(handle, layer, text, x, y, *,
              entity_type="TEXT", source_file="test.dxf", **kw):
        return CADPrimitive(
            handle=handle, entity_type=entity_type, layer=layer,
            geometry=Point(float(x), float(y)), text_content=text,
            source_file=source_file, **kw,
        )
    return _make


# ── 小 DXF 样例（层1 与端到端输入）──────────────────

@pytest.fixture
def small_dxf(tmp_path) -> str:
    """ezdxf 动态生成小 DXF，返回路径。

    内容（5 实体，50万量级坐标模拟投影米，默认透传不转换）：
      - POINT @ IMB            (500100, 3000100)   几何图元
      - POINT @ 基站           (500300, 3000300)   几何图元（中文图层）
      - LWPOLYLINE 开放 @ CABLE 3点折线            几何图元
      - LWPOLYLINE 闭合 @ ZNRO 4点矩形             几何图元（is_closed=True）
      - TEXT @ IMB "基站设备"   (500100, 3000105)   标注（parse_dxf 分流到 annotations）

    parse_dxf 期望 → (4 primitives, 1 annotation)
    """
    path = tmp_path / "small.dxf"
    doc = ezdxf.new("R2010")
    msp = doc.modelspace()

    msp.add_point((500100, 3000100), dxfattribs={"layer": "IMB"})
    msp.add_point((500300, 3000300), dxfattribs={"layer": "基站"})
    msp.add_lwpolyline(
        [(500100, 3000100), (500120, 3000120), (500150, 3000150)],
        dxfattribs={"layer": "CABLE"},
    )
    msp.add_lwpolyline(
        [(499900, 2999900), (500400, 2999900),
         (500400, 3000400), (499900, 3000400)],
        close=True, dxfattribs={"layer": "ZNRO"},
    )
    msp.add_text("基站设备", dxfattribs={
        "layer": "IMB", "insert": (500100, 3000105)})

    doc.saveas(str(path))
    return str(path)
