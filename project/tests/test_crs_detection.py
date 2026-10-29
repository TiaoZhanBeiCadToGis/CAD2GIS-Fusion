# -*- coding: utf-8 -*-
"""test_crs_detection.py — CAD 输入坐标系类型检测(detect_crs)

测 utils.detect_crs 对不同坐标量级的判定:
  - 投影米(UTM 量级)→ projected_meters + UTM 候选带
  - 经纬度(4326 量级)→ geographic
  - Web Mercator(3857 量级,easting 超 1e7)→ web_mercator_likely
  - 本地小坐标 → local_unknown
  - 空 modelspace / 哨兵值 / 缺 INSUNITS / 异常 → unknown 或降级

口径:检测只读 header + 坐标量级,不写推断 EPSG(带号未确证,留给甲方配准)。
"""

from __future__ import annotations

from pathlib import Path

import ezdxf
import pytest

from cad2gis.utils import detect_crs


def test_independent_coordinate_note_overrides_utm_magnitude_guess():
    doc = ezdxf.new()
    doc.modelspace().add_line((70000,-20000),(370000,3185000))
    doc.modelspace().add_text('坐标系为独立坐标系。', dxfattribs={'insert': (70000,-20000)})
    result = detect_crs(doc)
    assert result['coord_type'] == 'source_declared_local'
    assert result['candidate_epsg'] == []
    assert result['coordinate_evidence']['declared_local_crs']


def test_geodata_zero_design_point_is_a_valid_origin():
    doc=ezdxf.new('R2013')
    doc.modelspace().add_line((0,0),(20,10))
    data=doc.modelspace().new_geodata()
    data.dxf.coordinate_type=1
    data.dxf.design_point=(0,0,0)
    data.dxf.reference_point=(685710,9185968,0)
    data.dxf.north_direction=(0,1)
    result=detect_crs(doc)['embedded_geodata']
    assert result['design_point']==[0.0,0.0]
    assert result['reference_point']==[685710.0,9185968.0]
    assert result['requires_local_grid_transform'] is True


# ── 投影米(UTM 量级)──────────────────────────────────

class TestProjectedMeters:
    """easting/northing 在 UTM 量级(~1e5-8e5 / ~1e6-1e7)"""

    def test_synthetic_utm_morocco_scale(self):
        """合成 UTM 量级坐标(摩洛哥 AGA 实测量级)→ projected_meters + 候选带"""
        doc = ezdxf.new()
        msp = doc.modelspace()
        # AGA 实测中心 (618291, 3706007),UTM 29N 卡萨布兰卡一带
        msp.add_line((617888, 3705043), (618695, 3706972))
        r = detect_crs(doc)
        assert r["coord_type"] == "projected_meters"
        assert r["unit"] == "meters"
        assert r["candidate_epsg"]  # 非空
        # 摩洛哥 lat≈33,北半球带 32628-32631 应在候选里
        assert 32629 in r["candidate_epsg"]
        assert r["center"] == pytest.approx([618291.5, 3706007.5], rel=1e-4)

    def test_morocco_dxf_regression(self):
        """真实 morocco.dxf 回归(若存在)"""
        path = (
            Path(__file__).resolve().parents[1]
            / "data"
            / "temp"
            / "morocco.dxf"
        )
        if not path.exists():
            pytest.skip("data/temp/morocco.dxf 不存在(大文件,可选回归)")
        doc = ezdxf.readfile(path)
        r = detect_crs(doc)
        assert r["coord_type"] == "projected_meters"
        assert r["insunits"] == 6
        assert 32629 in r["candidate_epsg"]
        # 带号未确证:多个北半球带都在候选里
        assert len(r["candidate_epsg"]) >= 3


# ── 经纬度(4326 量级)─────────────────────────────────

class TestGeographic:
    def test_latlon_wgs84(self):
        """经纬度量级 → geographic,不反查 UTM"""
        doc = ezdxf.new()
        msp = doc.modelspace()
        msp.add_line((-7.6, 33.5), (-7.5, 33.6))  # 卡萨布兰卡经纬度
        r = detect_crs(doc)
        assert r["coord_type"] == "geographic"
        assert r["candidate_epsg"] == []  # 地理坐标不反查 UTM

    def test_latlon_span_limit(self):
        """跨度超 5° 不判 geographic(避免大范围投影米误判)"""
        doc = ezdxf.new()
        msp = doc.modelspace()
        msp.add_line((-7.0, 33.0), (10.0, 45.0))  # 跨度 17°
        r = detect_crs(doc)
        assert r["coord_type"] != "geographic"


# ── Web Mercator(3857 量级)───────────────────────────

class TestWebMercator:
    def test_indonesia_scale_easting_gt_1e7(self):
        """easting 超 1e7(印尼 GORONTALO 实测≈1368万)→ web_mercator_likely"""
        doc = ezdxf.new()
        msp = doc.modelspace()
        msp.add_line((13679000, 67000), (13688000, 70000))
        r = detect_crs(doc)
        assert r["coord_type"] == "web_mercator_likely"
        assert r["candidate_epsg"] == []  # Web Mercator 不反查 UTM
        assert "3857" in r["note"]


# ── 本地小坐标 / 空 / 异常 ────────────────────────────

class TestLocalAndEdgeCases:
    def test_local_small_coords(self):
        """小跨度小量级 → local_unknown"""
        doc = ezdxf.new()
        msp = doc.modelspace()
        msp.add_line((100, 200), (300, 400))
        r = detect_crs(doc)
        assert r["coord_type"] == "local_unknown"

    def test_empty_modelspace(self):
        """空 modelspace → unknown(bbox 回退后仍哨兵)"""
        doc = ezdxf.new()
        r = detect_crs(doc)
        assert r["coord_type"] == "unknown"
        assert r["center"] is None

    def test_missing_insunits(self):
        """删 $INSUNITS → unit=unknown,但 coord_type 仍按坐标量级判"""
        doc = ezdxf.new()
        msp = doc.modelspace()
        msp.add_line((617888, 3705043), (618695, 3706972))
        del doc.header["$INSUNITS"]
        r = detect_crs(doc)
        assert r["unit"] == "unknown"
        assert r["coord_type"] == "projected_meters"  # 量级判定不依赖单位

    def test_exception_returns_unknown(self):
        """传入非法对象 → unknown,不抛"""
        r = detect_crs(object())  # 无 header 属性
        assert r["coord_type"] == "unknown"
        assert r["candidate_epsg"] == []


# ── 南半球过滤 ────────────────────────────────────────

class TestHemisphereFilter:
    def test_north_projection_excludes_south_zones(self):
        """北半球投影(northing 3.7M)反查南半球带得 lat≈-56,应排除"""
        doc = ezdxf.new()
        msp = doc.modelspace()
        msp.add_line((617888, 3705043), (618695, 3706972))
        r = detect_crs(doc)
        assert r["coord_type"] == "projected_meters"
        # 候选全是北半球 326xx,不含南半球 327xx
        assert all(32600 <= e < 32700 for e in r["candidate_epsg"])
        assert not any(32700 <= e < 32800 for e in r["candidate_epsg"])
