# -*- coding: utf-8 -*-
"""
design_checker.py — 设计合理性检查模块

7大类校验规则，源自 data/reference/field_specs/图层表字段说明和数据校验规则.xlsx

校验类别：
  1. 文件完整性检查 — 8个图层文件是否齐全
  2. 坐标系一致性检查 — 图层坐标系是否统一
  3. 空图层检查 — 图层是否为空
  4. 图层字段检查 — 必填字段非空 + CODE唯一
  5. 孤立性检查 — 跨图层引用完整性（4组双向绑定）
  6. 几何检测 — 多边形重叠/点在面内/端点重合/自环检测
  7. 数据检测 — 容量/端口数逻辑约束
"""

from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from pyproj import CRS
from shapely.geometry import Point
from shapely.strtree import STRtree

from .models import (
    DesignHealthReport,
    ErrorAnalysis,
    GISFeature,
)
from .service_zone_identity import is_service_range

logger = logging.getLogger(__name__)

# 8个标准图层
REQUIRED_LAYERS = ["IMB", "SITE", "BOITE", "CABLE", "PTECH", "INFRASTRUCTURE", "ZNRO", "ZPM"]
SERVICE_ROOT_SITE_TYPES = {"PM", "FDT", "SRO"}
# Morocco uses PBO while Indonesia uses FAT (Fiber Access Terminal) for the
# same last-level subscriber service role.  Cross-layer checks must follow
# that semantic role instead of accepting only one country's label.
SERVICE_TERMINAL_BOITE_TYPES = {"PBO", "FAT"}

# ZPM 字段别名：xlsx校验规则4.11使用 REF_PM，ZPM字段明细使用 REF_SRO。
# 真实数据两种列名都可能存在，任一非空即视为该字段有值；输出阶段同步两者。
# 注意：REF_PM 在 BOITE/CABLE 是真实字段，故别名仅对 ZPM 层生效。
# 2026-07-22 扩：跨层拼写差异(EJA 系列 ADRESSSE 拼错 vs HCA ADRESSE 正确；
# IMB COMPLEMEN vs COMPL_NUM)，双向互指兜底。来源 reference_output_analysis 第3节实测。
FIELD_ALIASES_BY_LAYER: Dict[str, Dict[str, str]] = {
    "ZPM": {"REF_PM": "REF_SRO", "REF_SRO": "REF_PM"},
    "BOITE": {"ADRESSSE": "ADRESSE", "ADRESSE": "ADRESSSE"},
    "PTECH": {"ADRESSSE": "ADRESSE", "ADRESSE": "ADRESSSE"},
    "SITE": {"ADRESSSE": "ADRESSE", "ADRESSE": "ADRESSSE"},
    "IMB": {"COMPLEMEN": "COMPL_NUM", "COMPL_NUM": "COMPLEMEN"},
}


# 字段→码表文件映射(值域校验,码表 csv 放 config/value_domains/)。
# 码表来源:赛方成品 Shape/l_*.csv(需复制到 config/value_domains/ 才生效;空则跳过)。
VALUE_DOMAIN_MAP: Dict[str, str] = {
    "TYPE": "Type boite.csv",        # BOITE.TYPE → BPE/PBO/BPI/PTO
    "TYPE_CABLE": "l_cable_type.csv",
    "TYPE_FIBRE": "l_fibre_type.csv",
    "TYPE_STRUCTURE": "l_boite_type_structure.csv",  # BOITE.TYPE_STRUCTURE → TRANSPORT/DISTRIBUTION
    "MODE_POSE": "l_mode_pose.csv",
    "TYPE_BATIM": "l_imb_bat.csv",
    "TYPE_CLIEN": "l_imb_type.csv",
    "NATURE": "l_ptc_nature.csv",
    "STATUT": "l_statut.csv",
}


# ──────────────────────────────────────────────────────────────
# 校验结果项
# ──────────────────────────────────────────────────────────────

@dataclass
class ValidationItem:
    """单条校验结果"""
    rule_id: str            # 如 "4.10", "5.10"
    category: str           # 如 "字段检查", "孤立性检查"
    layer: str              # 涉及图层
    severity: str           # ERROR / WARNING / INFO
    message: str            # 问题描述
    handle: str = ""        # 涉及要素Handle
    detail: Dict[str, Any] = field(default_factory=dict)


# ──────────────────────────────────────────────────────────────
# 主校验器
# ──────────────────────────────────────────────────────────────

class DesignChecker:
    """
    设计合理性检查器

    输入：按图层分组的 GISFeature 字典 {layer_name: List[GISFeature]}
    输出：DesignHealthReport + List[ValidationItem]
    """

    def __init__(self, layer_fields_path: Optional[str] = None):
        self.layer_fields = self._load_layer_fields(layer_fields_path)
        self.value_domains = self._load_value_domains()
        self.items: List[ValidationItem] = []

    @staticmethod
    def _load_value_domains() -> Dict[str, set]:
        """加载 config/value_domains/ 码表为 {字段: 值集合}。空目录则返回空(校验跳过)。"""
        vd_dir = Path(__file__).resolve().parent.parent / "config" / "value_domains"
        domains: Dict[str, set] = {}
        if not vd_dir.is_dir():
            return domains
        for field, fname in VALUE_DOMAIN_MAP.items():
            p = vd_dir / fname
            if not p.is_file():
                continue
            vals = set()
            try:
                with open(p, "r", encoding="utf-8-sig") as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        v = line.split(";")[0].strip()  # 分号分隔,取第一列
                        if v:
                            vals.add(v)
            except Exception as ex:
                logger.warning("加载码表 %s 失败: %s", fname, ex)
            if vals:
                domains[field] = vals
        return domains

    @staticmethod
    def _load_layer_fields(path: Optional[str] = None) -> Dict[str, Any]:
        if path is None:
            default = Path(__file__).resolve().parent.parent / "config" / "layer_fields.json"
            if default.is_file():
                with open(default, "r", encoding="utf-8") as f:
                    return json.load(f)
        elif Path(path).is_file():
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        return {}

    def check_all(
        self,
        features_by_layer: Dict[str, List[GISFeature]],
        source_epsg: Optional[int] = None,
        expected_epsg: Optional[int] = None,
        endpoint_tolerance: float = 0.001,
    ) -> Tuple[DesignHealthReport, List[ValidationItem]]:
        """执行全部7类校验，返回报告和详细校验项

        Args:
            endpoint_tolerance: 6.6 端点重合检查容差（源投影米）。默认 0.001（赛方
                成品理想精度）；pipeline 传 endpoint_link_tolerance（CAD 输入误差
                容差，默认 1.0），与 link_endpoints 共用保证填的 ORIGINE 不误报。
        """
        self.items = []
        self._endpoint_tolerance = float(endpoint_tolerance)
        # Stage 6 runs after reprojection.  ``endpoint_tolerance`` is defined
        # in source metres, so geographic delivery coordinates (normally
        # EPSG:4326) need a local metre-to-degree conversion before Shapely
        # distance/equality checks.  Otherwise a millimetre-scale reprojection
        # residue can be reported as an isolated enclosure, while passing the
        # raw value ``1.0`` to ``equals_exact`` would incorrectly mean 1 degree.
        geometry_epsg = expected_epsg if expected_epsg is not None else source_epsg
        try:
            self._geometry_crs_is_geographic = bool(
                geometry_epsg is not None and CRS.from_epsg(geometry_epsg).is_geographic
            )
        except Exception:
            self._geometry_crs_is_geographic = False

        self._check_layer_completeness(features_by_layer)
        self._check_coordinate_consistency(features_by_layer, source_epsg, expected_epsg)
        self._check_empty_layers(features_by_layer)
        self._check_fields(features_by_layer)
        self._check_value_domain(features_by_layer)
        self._check_isolation(features_by_layer)
        self._check_geometry(features_by_layer)
        self._check_data_logic(features_by_layer)

        report = self._build_report(features_by_layer)
        return report, self.items

    def _geometry_tolerance(self, geometry: Any) -> float:
        """Return the configured metre tolerance in current geometry units."""
        tolerance = float(getattr(self, "_endpoint_tolerance", 0.001))
        if not getattr(self, "_geometry_crs_is_geographic", False):
            return tolerance
        if geometry is None or geometry.is_empty:
            return tolerance / 111_320.0
        point = geometry if geometry.geom_type == "Point" else geometry.representative_point()
        latitude = max(-89.999999, min(89.999999, float(point.y)))
        radians = math.radians(latitude)
        metres_per_degree_latitude = (
            111_132.92
            - 559.82 * math.cos(2.0 * radians)
            + 1.175 * math.cos(4.0 * radians)
        )
        metres_per_degree_longitude = max(
            1.0,
            111_412.84 * math.cos(radians)
            - 93.5 * math.cos(3.0 * radians),
        )
        # Shapely uses an isotropic coordinate-space radius.  Dividing by the
        # smaller local metres-per-degree value conservatively includes every
        # displacement that is within the configured metric tolerance.
        return tolerance / min(
            metres_per_degree_latitude,
            metres_per_degree_longitude,
        )

    # ── 1. 文件完整性检查 ──

    def _check_layer_completeness(self, fbl: Dict[str, List[GISFeature]]) -> None:
        missing = [l for l in REQUIRED_LAYERS if l not in fbl or not fbl[l]]
        if missing:
            self.items.append(ValidationItem(
                rule_id="1.10",
                category="文件完整性",
                layer="ALL",
                severity="WARNING",
                message=(
                    "源图无可证实要素，交付中保留空图层: "
                    f"{', '.join(missing)}"
                ),
                detail={"missing_layers": missing},
            ))

    # ── 2. 坐标系一致性检查 ──

    def _check_coordinate_consistency(
        self,
        fbl: Dict[str, List[GISFeature]],
        source_epsg: Optional[int],
        expected_epsg: Optional[int],
    ) -> None:
        if source_epsg and expected_epsg and source_epsg != expected_epsg:
            self.items.append(ValidationItem(
                rule_id="2.00",
                category="坐标系一致性",
                layer="ALL",
                severity="INFO",
                message=f"源坐标系(EPSG:{source_epsg})与目标坐标系(EPSG:{expected_epsg})不一致",
            ))

    # ── 3. 空图层检查 ──

    def _check_empty_layers(self, fbl: Dict[str, List[GISFeature]]) -> None:
        for layer in REQUIRED_LAYERS:
            if layer in fbl and len(fbl[layer]) == 0:
                self.items.append(ValidationItem(
                    rule_id="3.00",
                    category="空图层",
                    layer=layer,
                    severity="WARNING",
                    message=f"图层 {layer} 无源证据，按规范保留为空",
                ))

    # ── 4. 图层字段检查 ──

    def _check_fields(self, fbl: Dict[str, List[GISFeature]]) -> None:
        for layer_name, features in fbl.items():
            if not features or layer_name not in self.layer_fields:
                continue

            layer_def = self.layer_fields[layer_name]
            # 必填非空字段取 rule_required（xlsx校验规则4.x口径，覆盖部分 required=C/N 的字段，
            # 如 BOITE.REF_NRO/PTECH.NB_BOITIERS 等）。严格对齐校验规则sheet，不回退 required——
            # 后者口径更窄（IMB.NOM_BATIMENT/QUARTIER 字段表标O但规则4未列为必填非空）。
            required_fields = [
                f["name"] for f in layer_def.get("fields", [])
                if f.get("rule_required") == "O"
            ]
            if not required_fields:
                logger.warning(
                    "图层 %s 的 layer_fields 无 rule_required 字段，规则4非空检查跳过"
                    "（请确认 layer_fields.json 版本>=2026-07-19）", layer_name,
                )
                # 不 continue：4a 的空列表自然不报错，4b CODE唯一性检查仍需执行

            # 4a: 必填字段非空检查
            codes_seen: Set[str] = set()
            for feat in features:
                props = feat.to_geojson_properties()
                for fname in required_fields:
                    if not self._has_value(props, layer_name, fname):
                        self.items.append(ValidationItem(
                            rule_id="4.10",
                            category="字段检查",
                            layer=layer_name,
                            # These are target GIS business-schema fields, not
                            # necessarily present in CAD.  The converter must
                            # leave unknown values blank instead of fabricating
                            # them, so absence is an audit warning rather than
                            # a blocking conversion error.
                            severity="WARNING",
                            message=f"目标业务字段 {fname} 在 CAD 证据中为空",
                            handle=feat.handle,
                        ))

                # 4b: CODE唯一性检查
                code = props.get("CODE", "")
                if code:
                    if code in codes_seen:
                        self.items.append(ValidationItem(
                            rule_id="4.20",
                            category="字段检查",
                            layer=layer_name,
                            severity="ERROR",
                            message=f"CODE重复: {code}",
                            handle=feat.handle,
                        ))
                    codes_seen.add(code)

    # ── 4c. 值域检查(码表校验)──

    def _check_value_domain(self, fbl: Dict[str, List[GISFeature]]) -> None:
        """对 TYPE/MODE_POSE 等字段做值域校验(值不在码表则 WARNING)。

        项目输出无这些字段时跳过(不报错)。码表来源 config/value_domains/。
        """
        if not self.value_domains:
            return
        for layer_name, features in fbl.items():
            if not features:
                continue
            for feat in features:
                props = feat.to_geojson_properties()
                for field, domain in self.value_domains.items():
                    # TYPE is overloaded across the eight-layer schema. The
                    # loaded Type boite.csv is authoritative only for BOITE.
                    if field == "TYPE" and layer_name != "BOITE":
                        continue
                    val = props.get(field)
                    if val is None or str(val).strip() == "":
                        continue
                    val_s = str(val).strip()
                    if val_s in domain:
                        continue
                    # 别名兜底
                    alias = FIELD_ALIASES_BY_LAYER.get(layer_name, {}).get(field)
                    if alias:
                        av = props.get(alias)
                        if av is not None and str(av).strip() in domain:
                            continue
                    self.items.append(ValidationItem(
                        rule_id="4.30",
                        category="值域检查",
                        layer=layer_name,
                        severity="WARNING",
                        message=f"{field}={val_s!r} 不在码表({len(domain)}个合法值)",
                        handle=feat.handle,
                    ))

    # ── 5. 孤立性检查 ──

    def _check_isolation(self, fbl: Dict[str, List[GISFeature]]) -> None:
        site_codes = self._get_code_map(fbl.get("SITE", []))
        boite_codes = self._get_code_map(fbl.get("BOITE", []))
        # An absent operator cable CODE must not hide evidenced endpoint links.
        cable_items = [(self._device_code(f) or f.handle, f) for f in fbl.get("CABLE", [])]
        formal_zones = [f for f in fbl.get("ZPM", []) if not is_service_range(f)]
        zpm_codes = self._get_code_map(formal_zones)
        service_range_only = bool(fbl.get("ZPM")) and not formal_zones

        # PM、FDT、SRO 都是统一 SITE 模型中的服务区根；图纸使用哪一种
        # 名称不改变 REF_PM/REF_SRO 的引用语义。
        site_pm_codes = {
            code: feat for code, feat in site_codes.items()
            if self._get_prop(feat, "TYPE") in SERVICE_ROOT_SITE_TYPES
        }
        site_cable_root_codes = {
            code: feat for code, feat in site_codes.items()
            if self._get_prop(feat, "TYPE") in SERVICE_ROOT_SITE_TYPES
        }

        # Physical connectivity uses all source-confirmed cables.  Role-based
        # PM checks below still use only explicit DISTRIBUTION cables.  This
        # distinction is essential when the drawing does not state roles.
        all_endpoint_codes: Set[str] = set()
        # 收集每个PM对应的光缆
        pm_to_cables: Dict[str, List[str]] = {}
        unknown_role_roots: Set[str] = set()
        endpoint_graph: Dict[str, Set[str]] = {}
        for code, feat in cable_items:
            cable_type = self._get_prop(feat, "TYPE_CABLE")
            orig = self._get_prop(feat, "ORIGINE")
            extre = self._get_prop(feat, "EXTREMITE")
            if orig:
                all_endpoint_codes.add(orig)
            if extre:
                all_endpoint_codes.add(extre)
            if orig and extre and orig != extre:
                endpoint_graph.setdefault(orig, set()).add(extre)
                endpoint_graph.setdefault(extre, set()).add(orig)
            if not cable_type:
                unknown_role_roots.update({orig, extre}.intersection(site_cable_root_codes))
            if cable_type != "DISTRIBUTION":
                continue
            ref_pm = self._get_prop(feat, "REF_PM")
            if ref_pm:
                pm_to_cables.setdefault(ref_pm, []).append(code)
            # A declared distribution cable's actual root endpoint is direct
            # connectivity evidence even when optional REF_PM is absent.
            if orig in site_cable_root_codes and orig != ref_pm:
                pm_to_cables.setdefault(orig, []).append(code)

        # A PBO may legitimately sit on the interior of a cable segment, not
        # only at ORIGINE/EXTREMITE.  The finalizer snaps every confirmed
        # device onto its carrier geometry, so include exact geometric
        # incidence in the connectivity audit.  A tiny tolerance only absorbs
        # floating-point reprojection noise; it does not hide real gaps.
        connected_asset_codes: Set[str] = set(all_endpoint_codes)
        cable_geometries = [
            feat.geometry for feat in fbl.get("CABLE", [])
            if feat.geometry is not None and not feat.geometry.is_empty
        ]
        for code, feat in {**boite_codes, **site_cable_root_codes}.items():
            geometry = feat.geometry
            if geometry is None or geometry.is_empty:
                continue
            incidence_tolerance = self._geometry_tolerance(geometry)
            if any(
                geometry.distance(line) <= incidence_tolerance
                for line in cable_geometries
            ):
                connected_asset_codes.add(code)

        # 收集每个PM对应的PBO
        pm_to_pbos: Dict[str, List[str]] = {}
        for code, feat in boite_codes.items():
            boite_type = self._get_prop(feat, "TYPE")
            if boite_type in SERVICE_TERMINAL_BOITE_TYPES:
                ref_pm = self._get_prop(feat, "REF_PM")
                if ref_pm:
                    pm_to_pbos.setdefault(ref_pm, []).append(code)
                elif code in endpoint_graph:
                    # A unique service root in the explicit endpoint component
                    # proves connection, without filling an unobserved REF_PM.
                    pending, seen = [code], set()
                    while pending:
                        node = pending.pop()
                        if node not in seen:
                            seen.add(node)
                            pending.extend(endpoint_graph.get(node, set()) - seen)
                    roots = seen.intersection(site_pm_codes)
                    if len(roots) == 1:
                        pm_to_pbos.setdefault(next(iter(roots)), []).append(code)

        # ── 5.1: SITE(PM) ↔ ZPM 双向孤立性 ──
        # 正向：每个PM必须有同CODE的ZPM
        for code, feat in site_pm_codes.items():
            if code not in zpm_codes:
                self.items.append(ValidationItem(
                    rule_id="5.10",
                    category="孤立性检查",
                    layer="SITE/ZPM",
                    severity="WARNING" if service_range_only else "ERROR",
                    message=(f"SITE {code} 尚无核验的 PM 分区；当前 ZPM 输出的是源 FAT 服务范围"
                             if service_range_only else f"SITE PM {code} 在ZPM图层中无对应记录(有PM无片区)"),
                    handle=feat.handle,
                    detail={"source_service_range_is_not_pm_boundary": service_range_only},
                ))
        # 反向：每个ZPM必须有同CODE的PM
        for code, feat in zpm_codes.items():
            if code not in site_pm_codes:
                self.items.append(ValidationItem(
                    rule_id="5.10",
                    category="孤立性检查",
                    layer="SITE/ZPM",
                    severity="WARNING" if not site_pm_codes else "ERROR",
                    message=(
                        f"ZPM {code} 在SITE图层中无对应PM；源图未检出可证实PM，"
                        "不自动虚构设备"
                    ),
                    handle=feat.handle,
                ))

        # ── 5.2: SITE(PM) ↔ BOITE(PBO) 主从双向孤立性 ──
        # 正向：PBO的REF_PM必须指向存在的PM
        for code, feat in boite_codes.items():
            boite_type = self._get_prop(feat, "TYPE")
            ref_pm = self._get_prop(feat, "REF_PM")
            if (
                boite_type in SERVICE_TERMINAL_BOITE_TYPES
                and ref_pm
                and ref_pm not in site_pm_codes
            ):
                self.items.append(ValidationItem(
                    rule_id="5.20",
                    category="孤立性检查",
                    layer="SITE/BOITE",
                    severity="ERROR",
                    message=f"BOITE PBO {code} 的REF_PM={ref_pm} 在SITE中无对应PM(分光盒归属不存在的光交)",
                    handle=feat.handle,
                ))
        # 反向：每个PM至少有一个PBO
        for code, feat in site_pm_codes.items():
            if code not in pm_to_pbos or len(pm_to_pbos[code]) == 0:
                self.items.append(ValidationItem(
                    rule_id="5.20",
                    category="孤立性检查",
                    layer="SITE/BOITE",
                    severity="ERROR",
                    message=f"SITE PM {code} 没有任何PBO分光盒(光交下无分光盒)",
                    handle=feat.handle,
                ))

        # ── 5.3: SITE(PM) ↔ CABLE(DISTRIBUTION) 主从双向孤立性 ──
        # 正向：CABLE的REF_PM必须指向存在的PM
        for code, feat in cable_items:
            cable_type = self._get_prop(feat, "TYPE_CABLE")
            ref_pm = self._get_prop(feat, "REF_PM")
            if (
                cable_type == "DISTRIBUTION"
                and ref_pm
                and ref_pm not in site_cable_root_codes
            ):
                self.items.append(ValidationItem(
                    rule_id="5.30",
                    category="孤立性检查",
                    layer="SITE/CABLE",
                    severity="ERROR",
                    message=f"CABLE {code} 的REF_PM={ref_pm} 在SITE中无对应PM(光缆归属不存在的光交)",
                    handle=feat.handle,
                ))
        # 反向：每个PM至少有一条DISTRIBUTION光缆
        for code, feat in site_cable_root_codes.items():
            if code not in pm_to_cables or len(pm_to_cables[code]) == 0:
                self.items.append(ValidationItem(
                    rule_id="5.30",
                    category="孤立性检查",
                    layer="SITE/CABLE",
                    severity="WARNING" if code in unknown_role_roots else "ERROR",
                    message=(f"SITE {code} 有源端点光缆连接，但源图未声明 DISTRIBUTION 角色"
                             if code in unknown_role_roots else f"SITE PM {code} 没有DISTRIBUTION光缆(光交无出线光缆)"),
                    handle=feat.handle,
                    detail={"connected_role_unstated": code in unknown_role_roots},
                ))

        # ── 5.4: CABLE端点 ↔ BOITE/SITE 双向孤立性 ──
        # 正向：ORIGINE/EXTREMITE应在BOITE(BPE/PBO)或SITE(PM)中
        for code, feat in cable_items:
            cable_type = self._get_prop(feat, "TYPE_CABLE")
            if cable_type != "DISTRIBUTION":
                continue
            orig = self._get_prop(feat, "ORIGINE")
            extre = self._get_prop(feat, "EXTREMITE")
            for ep_code, label in [(orig, "ORIGINE"), (extre, "EXTREMITE")]:
                if (
                    ep_code
                    and ep_code not in boite_codes
                    and ep_code not in site_cable_root_codes
                ):
                    self.items.append(ValidationItem(
                        rule_id="5.40",
                        category="孤立性检查",
                        layer="CABLE/BOITE/SITE",
                        severity="ERROR",
                        message=f"CABLE {code} 的{label}={ep_code} 在BOITE和SITE中均未找到(光缆端点悬空)",
                        handle=feat.handle,
                    ))

        # 逆向1：每个PM的CODE必须在CABLE端点中出现
        for code, feat in site_cable_root_codes.items():
            if code not in connected_asset_codes:
                self.items.append(ValidationItem(
                    rule_id="5.40",
                    category="孤立性检查",
                    layer="CABLE/SITE",
                    severity="ERROR",
                    message=f"SITE PM {code} 未被任何CABLE的ORIGINE/EXTREMITE引用(光交无光缆连接)",
                    handle=feat.handle,
                ))

        # 逆向2：所有BPE/PBO的CODE必须在CABLE端点中出现
        for code, feat in boite_codes.items():
            btype = self._get_prop(feat, "TYPE")
            if (
                btype in ({"BPE"} | SERVICE_TERMINAL_BOITE_TYPES)
                and code not in connected_asset_codes
            ):
                self.items.append(ValidationItem(
                    rule_id="5.40",
                    category="孤立性检查",
                    layer="CABLE/BOITE",
                    severity="ERROR",
                    message=f"BOITE {btype} {code} 未被任何CABLE引用(箱体无光缆连接,孤立无效箱体)",
                    handle=feat.handle,
                ))

    # ── 6. 几何检测 ──

    def _check_geometry(self, fbl: Dict[str, List[GISFeature]]) -> None:
        # ── 6.1/6.2: ZNRO/ZPM 多边形不可重叠（可共边/共端点） ──
        for layer_name in ["ZNRO", "ZPM"]:
            features = [f for f in fbl.get(layer_name, []) if f.geometry is not None]
            if len(features) < 2:
                continue
            geoms = [f.geometry for f in features if f.geometry is not None]
            if not geoms:
                continue
            tree = STRtree(geoms)
            for i, geom in enumerate(geoms):
                if geom is None:
                    continue
                candidates = tree.query(geom)
                for j in candidates:
                    if j <= i:
                        continue
                    other = geoms[j]
                    if geom.intersects(other) and not geom.touches(other):
                        source_range = is_service_range(features[i]) or is_service_range(features[j])
                        self.items.append(ValidationItem(
                            rule_id="6.10",
                            category="几何检测",
                            layer=layer_name,
                            severity="WARNING" if source_range else "ERROR",
                            message=(f"图层{layer_name}源服务范围相交；保留源形状，交叠住户归属需单独核验"
                                     if source_range else f"图层{layer_name}中存在重叠多边形(片区互相覆盖)"),
                            handle=features[i].handle,
                            detail={"handle2": features[j].handle, "source_service_range": source_range,
                                    "overlap_area_native_sq": geom.intersection(other).area},
                        ))

        # ── 6.3: SITE(PM) 必须在同CODE的ZPM范围内 ──
        # 规则：PM坐标 ∈ 同CODE的ZPM片区内
        site_pm = [
            f for f in fbl.get("SITE", [])
            if self._get_prop(f, "TYPE") == "PM"
        ]
        zpm_features = fbl.get("ZPM", [])
        zpm_code_map = self._get_code_map(zpm_features)
        for feat in site_pm:
            if feat.geometry is None:
                continue
            pt = feat.geometry.centroid if feat.geometry.geom_type != "Point" else feat.geometry
            code = self._get_prop(feat, "CODE")
            # 找同CODE的ZPM
            zpm_feat = zpm_code_map.get(code)
            if zpm_feat and zpm_feat.geometry is not None:
                if not zpm_feat.geometry.contains(pt):
                    self.items.append(ValidationItem(
                        rule_id="6.30",
                        category="几何检测",
                        layer="SITE/ZPM",
                        severity="ERROR",
                        message=f"SITE PM {code} 不在其对应ZPM范围内(光交坐标与归属片区不匹配)",
                        handle=feat.handle,
                    ))

        # ── 6.4: PBO 必须在归属ZPM范围内 ──
        # 规则：BOITE.REF_PM = SITE.CODE = ZPM.CODE, PBO坐标 ∈ ZPM多边形内
        boite_features = fbl.get("BOITE", [])
        for feat in boite_features:
            btype = self._get_prop(feat, "TYPE")
            if btype not in SERVICE_TERMINAL_BOITE_TYPES:
                continue
            if feat.geometry is None:
                continue
            pt = feat.geometry.centroid if feat.geometry.geom_type != "Point" else feat.geometry
            ref_pm = self._get_prop(feat, "REF_PM")
            if not ref_pm:
                continue
            zpm_feat = zpm_code_map.get(ref_pm)
            if zpm_feat and zpm_feat.geometry is not None:
                if not zpm_feat.geometry.contains(pt):
                    self.items.append(ValidationItem(
                        rule_id="6.40",
                        category="几何检测",
                        layer="BOITE/ZPM",
                        severity="ERROR",
                        message=f"BOITE PBO {self._get_prop(feat, 'CODE')} 不在归属ZPM {ref_pm} 范围内(分光盒越界)",
                        handle=feat.handle,
                    ))

        # ── 6.5: CABLE(DISTRIBUTION) 全部折点必须在归属ZPM范围内 ──
        cable_features = fbl.get("CABLE", [])
        # 摩洛哥这类“模型图”只有 FDT/ODF/Closure/PBO 拓扑，没有 SITE/ZPM
        # 面或 REF_PM 空间基准。其 DOWNSTREAM 判定来自 CAD 图层语义，不能
        # 把“缺少 ZPM 参照”误报为光缆越界/端点错误；待实际区域图层存在时，
        # 下面两项几何校验仍按原规则执行。
        if (
            not zpm_features
            and any(self._get_prop(f, "CABLE_DIRECTION") == "DOWNSTREAM"
                    for f in cable_features)
        ):
            logger.info("跳过 6.5/6.6：DOWNSTREAM 光缆缺少 SITE/ZPM 空间参照")
            return
        for feat in cable_features:
            cable_type = self._get_prop(feat, "TYPE_CABLE")
            if cable_type != "DISTRIBUTION":
                continue
            if feat.geometry is None:
                continue
            ref_pm = self._get_prop(feat, "REF_PM")
            if not ref_pm:
                continue
            zpm_feat = zpm_code_map.get(ref_pm)
            if zpm_feat is None or zpm_feat.geometry is None:
                continue
            coords = list(feat.geometry.coords)
            for k, coord in enumerate(coords):
                pt = Point(coord)
                if not zpm_feat.geometry.contains(pt):
                    self.items.append(ValidationItem(
                        rule_id="6.50",
                        category="几何检测",
                        layer="CABLE/ZPM",
                        severity="ERROR",
                        message=f"CABLE {self._get_prop(feat, 'CODE')} 第{k}个折点不在归属ZPM {ref_pm} 范围内(光缆越界)",
                        handle=feat.handle,
                        detail={"point_index": k, "coord": list(coord)},
                    ))

        # ── 6.6: 光缆端点与箱体坐标重合 + ORIGINE≠EXTREMITE ──
        # 构建BOITE和SITE的CODE→坐标映射（CODE 空兜底 INSTANCE_ID，与孤立性检查一致）
        boite_code_coord: Dict[str, Point] = {}
        for bf in boite_features:
            code = self._device_code(bf)
            if code and bf.geometry and bf.geometry.geom_type == "Point":
                boite_code_coord[code] = bf.geometry
        site_pm_code_coord: Dict[str, Point] = {}
        site_pm_list = [
            f for f in fbl.get("SITE", [])
            if self._get_prop(f, "TYPE") in SERVICE_ROOT_SITE_TYPES
        ]
        for sf in site_pm_list:
            code = self._device_code(sf)
            if code and sf.geometry and sf.geometry.geom_type == "Point":
                site_pm_code_coord[code] = sf.geometry

        for feat in cable_features:
            cable_type = self._get_prop(feat, "TYPE_CABLE")
            if cable_type != "DISTRIBUTION":
                continue
            if feat.geometry is None:
                continue
            coords = list(feat.geometry.coords)
            if len(coords) < 2:
                continue
            start_pt = Point(coords[0])
            end_pt = Point(coords[-1])
            orig = self._get_prop(feat, "ORIGINE")
            extre = self._get_prop(feat, "EXTREMITE")
            cable_code = self._get_prop(feat, "CODE")

            # 条件1：ORIGINE ≠ EXTREMITE（光缆不能自环）
            if orig and extre and orig == extre:
                self.items.append(ValidationItem(
                    rule_id="6.60",
                    category="几何检测",
                    layer="CABLE",
                    severity="ERROR",
                    message=f"CABLE {cable_code} 的ORIGINE={orig}与EXTREMITE相同(光缆自环)",
                    handle=feat.handle,
                ))

            # 条件2：ORIGINE对应的设备坐标必须与线起点或终点重合
            if orig:
                device_pt = boite_code_coord.get(orig) or site_pm_code_coord.get(orig)
                if device_pt is not None:
                    tolerance = self._geometry_tolerance(device_pt)
                    if not device_pt.equals_exact(start_pt, tolerance) and \
                       not device_pt.equals_exact(end_pt, tolerance):
                        self.items.append(ValidationItem(
                            rule_id="6.60",
                            category="几何检测",
                            layer="CABLE/BOITE",
                            severity="ERROR",
                            message=f"CABLE {cable_code} 的ORIGINE={orig} 坐标与线端点不重合(光缆与设备分离)",
                            handle=feat.handle,
                        ))

            # 条件2：EXTREMITE对应的设备坐标必须与线起点或终点重合
            if extre:
                device_pt = boite_code_coord.get(extre) or site_pm_code_coord.get(extre)
                if device_pt is not None:
                    tolerance = self._geometry_tolerance(device_pt)
                    if not device_pt.equals_exact(start_pt, tolerance) and \
                       not device_pt.equals_exact(end_pt, tolerance):
                        self.items.append(ValidationItem(
                            rule_id="6.60",
                            category="几何检测",
                            layer="CABLE/BOITE",
                            severity="ERROR",
                            message=f"CABLE {cable_code} 的EXTREMITE={extre} 坐标与线端点不重合(光缆与设备分离)",
                            handle=feat.handle,
                        ))

    # ── 7. 数据检测 ──

    def _check_data_logic(self, fbl: Dict[str, List[GISFeature]]) -> None:
        site_codes = self._get_code_map(fbl.get("SITE", []))
        boite_codes = self._get_code_map(fbl.get("BOITE", []))
        cable_codes = self._get_code_map(fbl.get("CABLE", []))

        site_pm_codes = {
            code: feat for code, feat in site_codes.items()
            if self._get_prop(feat, "TYPE") in SERVICE_ROOT_SITE_TYPES
        }

        # ── 7.1: PBO的NB_FIBRE_UTIL ≤ CAPACITE ──
        # 分光盒覆盖入户数不超过最大端口数
        for feat in fbl.get("BOITE", []):
            btype = self._get_prop(feat, "TYPE")
            if btype in SERVICE_TERMINAL_BOITE_TYPES:
                util = self._get_prop_int(feat, "NB_FIBRE_UTIL")
                capacite = self._get_prop_int(feat, "CAPACITE")
                if util > 0 and capacite > 0 and util > capacite:
                    self.items.append(ValidationItem(
                        rule_id="7.10",
                        category="数据检测",
                        layer="BOITE",
                        severity="ERROR",
                        message=f"PBO {self._get_prop(feat, 'CODE')} "
                                f"NB_FIBRE_UTIL({util}) > CAPACITE({capacite})(入户数超过端口数)",
                        handle=feat.handle,
                    ))

        # ── 7.2: PM范围内PBO端口和 ≤ 光缆芯数和 ──
        # 步骤1：统计每个PM下的PBO的CAPACITE之和
        # 步骤2：统计每个PM为起点的DISTRIBUTION光缆的CAPACITE(芯数)之和
        # 步骤3：步骤1 ≤ 步骤2
        pm_pbo_cap_sum: Dict[str, int] = {}
        for code, feat in boite_codes.items():
            btype = self._get_prop(feat, "TYPE")
            # Keep the organiser's legacy PBO core/port check scoped to PBO.
            # An Indonesia FAT is still a subscriber terminal for topology,
            # but its CAPACITE is the number of subscriber/splitter ports; a
            # PON design may therefore serve many FAT ports from fewer feeder
            # fibres.  Comparing those quantities would reject a valid tree.
            if btype == "PBO":
                ref_pm = self._get_prop(feat, "REF_PM")
                cap = self._get_prop_int(feat, "CAPACITE")
                if ref_pm and cap > 0:
                    pm_pbo_cap_sum[ref_pm] = pm_pbo_cap_sum.get(ref_pm, 0) + cap

        pm_cable_cap_sum: Dict[str, int] = {}
        for code, feat in cable_codes.items():
            cable_type = self._get_prop(feat, "TYPE_CABLE")
            if cable_type == "DISTRIBUTION":
                orig = self._get_prop(feat, "ORIGINE")
                cap = self._get_prop_int(feat, "CAPACITE")
                if orig and cap > 0 and orig in site_pm_codes:
                    pm_cable_cap_sum[orig] = pm_cable_cap_sum.get(orig, 0) + cap

        for pm_code in site_pm_codes:
            pbo_sum = pm_pbo_cap_sum.get(pm_code, 0)
            cable_sum = pm_cable_cap_sum.get(pm_code, 0)
            if pbo_sum > 0 and cable_sum > 0 and pbo_sum > cable_sum:
                self.items.append(ValidationItem(
                    rule_id="7.20",
                    category="数据检测",
                    layer="SITE/BOITE/CABLE",
                    severity="ERROR",
                    message=f"PM {pm_code} 的PBO端口总和({pbo_sum}) > 光缆芯数总和({cable_sum})(分光盒总容量超光缆芯数)",
                    handle=site_pm_codes[pm_code].handle,
                ))

    # ── 辅助方法 ──

    @staticmethod
    def _has_value(props: Dict[str, Any], layer: str, field_name: str) -> bool:
        """判断某必填字段在 properties 中是否有非空值。

        空值定义：None / 空串 / 纯空白。对 ZPM 层做 REF_PM↔REF_SRO 别名兜底，
        任一非空即视为有值（兼容 xlsx 校验规则4.11 的 REF_PM/REF_SRO 笔误）。
        """
        val = props.get(field_name)
        if val is not None and str(val).strip() != "":
            return True
        alias = FIELD_ALIASES_BY_LAYER.get(layer, {}).get(field_name)
        if alias:
            aval = props.get(alias)
            if aval is not None and str(aval).strip() != "":
                return True
        return False

    @staticmethod
    def _get_prop(feat: GISFeature, field_name: str) -> str:
        props = feat.to_geojson_properties()
        val = props.get(field_name, "")
        return str(val) if val is not None else ""

    @staticmethod
    def _get_prop_int(feat: GISFeature, field_name: str) -> int:
        try:
            return int(DesignChecker._get_prop(feat, field_name))
        except (ValueError, TypeError):
            return 0

    @staticmethod
    def _device_code(feat: GISFeature) -> str:
        """设备要素的引用主键：fixed_props["CODE"] 优先，否则 INSTANCE_ID 兜底

        孤立性检查(5.4/6.6 等)按 CODE 字段建设备映射，但 INSTANCE_CODE 提取
        (#39/#43)后存在 INSTANCE_ID 字段、未同步到 fixed_props["CODE"]——
        CODE 空时兜底 INSTANCE_ID，让孤立性检查对有 instance_id 的设备生效。
        两者语义同（FTTH 实例编号），兜底安全。仅用于建设备映射（被引用方），
        要素自身 CODE（报错消息）仍用 _get_prop("CODE")。
        """
        code = feat.fixed_props.get("CODE")
        if code and str(code).strip():
            return str(code)
        if feat.instance_id and str(feat.instance_id).strip():
            return str(feat.instance_id)
        return ""

    @staticmethod
    def _get_code_map(features: List[GISFeature]) -> Dict[str, GISFeature]:
        result = {}
        for f in features:
            code = DesignChecker._device_code(f)
            if code:
                result[code] = f
        return result

    def _build_report(self, fbl: Dict[str, List[GISFeature]]) -> DesignHealthReport:
        total = sum(len(fs) for fs in fbl.values())
        errors = [i for i in self.items if i.severity == "ERROR"]
        warnings = [i for i in self.items if i.severity == "WARNING"]

        error_analysis = ErrorAnalysis(
            integrity={"missing_layer": sum(1 for e in errors if e.category == "文件完整性"),
                       "missing_feature": sum(1 for e in errors if e.category == "空图层"),
                       "missing_attribute": sum(1 for e in errors if e.category == "字段检查")},
            accuracy={"position_error": 0,
                      "geometry_type_error": 0,
                      "semantic_error": sum(1 for e in errors if e.category == "孤立性检查"),
                      "attribute_value_error": sum(1 for e in errors if e.category == "数据检测")},
            consistency={"topology_error": sum(1 for e in errors if e.category == "几何检测")},
        )

        # v2: scale-invariant affected-object rate; missing source attributes
        # are a separate readiness metric, not evidence of conversion damage.
        defects = {}
        for item in self.items:
            if item.rule_id == "4.10" or item.severity not in {"ERROR", "WARNING"}:
                continue
            if not item.handle and item.severity == "WARNING":
                continue  # source CRS/empty-layer context is reported separately
            weight = 1.0 if item.severity == "ERROR" else 0.25
            key = (item.layer, item.handle or item.rule_id)
            defects[key] = max(defects.get(key, 0), weight)
        global_errors = [i for i in errors if not i.handle]
        score = max(0.0, 1 - sum(defects.values()) / max(total, 1)) if total else 0.0
        if global_errors:
            score = 0.0
        opportunities = sum(len(fs) * sum(f.get("rule_required") == "O"
            for f in self.layer_fields.get(layer, {}).get("fields", []))
            for layer, fs in fbl.items())
        missing = sum(i.rule_id == "4.10" for i in self.items)
        breakdown = {"version": "affected-objects-v2", "denominator": total,
            "affected_objects": len(defects), "weighted_affected": sum(defects.values()),
            "error_objects": sum(v == 1 for v in defects.values()),
            "warning_weight": 0.25, "global_errors": len(global_errors),
            "required_field_opportunities": opportunities, "missing_fields": missing,
            "attribute_completeness": max(0, 1-missing/opportunities) if opportunities else None,
            "scope": "formal_output_structural_checks_not_accuracy",
            "source_completeness": "not_measured_without_independent_gt"}

        return DesignHealthReport(
            total_entities=total,
            # 映射率 = 成功识别类型(standard_code 非空)的图元占比，
            # 与"字段缺失"解耦——一个图元可能类型已识别但缺字段，
            # 故按 standard_code 统计而非字段检查项数（后者会重复计数致负值）。
            mapped_entities=sum(
                1 for fs in fbl.values() for f in fs if f.standard_code
            ),
            unmapped_entities=[
                {"handle": f.handle, "layer": f.layer,
                 "message": "未识别类型: standard_code 为空"}
                for fs in fbl.values() for f in fs if not f.standard_code
            ],
            missing_types=[],
            topology_issues=[{"message": i.message, "layer": i.layer}
                            for i in self.items if i.category == "几何检测"],
            error_analysis=error_analysis,
            geometry_relation_issues=[{"type": "geometry", "handle1": i.handle, "layer": i.layer}
                                     for i in self.items if i.category == "几何检测"],
            score=score,
            score_breakdown=breakdown,
            warnings=[i.message for i in warnings],
            suggestions=[f"修复{len(errors)}个错误, {len(warnings)}个警告"],
        )
