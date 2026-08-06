"""
一次性脚本：基于「有问题字段校对.xlsx」生成校正后的配置文件。
运行后输出到 config/ 目录，覆盖现有文件。

产出：
  1. config/layer_fields.json      — 校正 required/rule_required + 字段名对齐
  2. config/field_truncation_aliases.json — 完整的 SHP 截断→标准字段名映射
  3. config/value_domains_observed.json   — 4套成品中观测到的实际值域（参考用）

数据来源：data/reference/field_specs/有问题字段校对.xlsx 两个 Sheet
  - 「图表」: 4套成品(EJA02/HCA02/HCA03/Plan)字段值横向对比
  - 「EJA02—MRJ02」: 单套成品逐层字段名/重复/空值检查
"""

import json
import copy
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = PROJECT_ROOT / "config"

# ============================================================
# 第一部分：required / rule_required 校正
# ============================================================
# 方法论（Excel 图表 Sheet 原文）：
#   "如果这个字段在四个图纸的属性表里全部填了，我们就说他是必填(O)，
#    如果他有的填了有的没填，我们就根据后面附表的来说它是C或者N"
#
# 解读：
#   4套全部「有数据」(非0/非NA/非NULL/非空) → O
#   部分有数据、部分空/0/NA → C
#   4套全部是 0/NULL/NA/NON 等占位值 → N
#
# 注意：SOUS_SOL 四套都是 NON → 判定为「有数据」（字段被填充了），
#       但 SOUS_SOL_COMMUN 三套 NON + 一套 0 → 判定为 N（全占位值）

REQUIRED_CORRECTIONS = {
    # ===== IMB =====
    "IMB": {
        "NB_LOC_PRO": {"required": "C", "rule_required": "C",
                        "_note": "EJA02/HCA02/HCA03=0, 仅 Plan 有真实数据"},
        "GESTION": {"required": "N", "rule_required": "N",
                     "_note": "EJA02=NA, HCA02=NR, HCA03=NR, Plan=NA → 全占位值"},
        "NUM_GESTION": {"required": "N", "rule_required": "N",
                         "_note": "仅 Plan=0, 其余空"},
        "COMMENT": {"required": "N", "rule_required": "N",
                     "_note": "4套全部 NULL"},
        "SOUS_SOL_COUNT": {"required": "N", "rule_required": "N",
                            "_note": "EJA02/HCA02/HCA03=NON, Plan=0 → 全占位值"},
        "TYPE_BATIMENT": {"required": "O", "rule_required": "O",
                           "_note": "总表留空但4套全部有值(IMMEUBLE/IMMEUBLE COLLECTIF) → 按方法论判O"},
    },
    # ===== BOITE =====
    "BOITE": {
        "REF_NRO": {"required": "O", "rule_required": "O",
                     "_note": "总表标记N，但4套全部有数据 → 按方法论判O"},
        "NB_LOGEMENT": {"required": "C", "rule_required": "C",
                         "_note": "EJA02/HCA02=有数据, HCA03/Plan=0 → 2/4"},
        "NB_SPLICES": {"required": "N", "rule_required": "N",
                        "_note": "EJA02/HCA02/Plan=0, 仅 HCA03=有数据 → 1/4"},
        "COMMENT": {"required": "N", "rule_required": "N",
                     "_note": "4套全部 NULL"},
    },
    # ===== CABLE =====
    "CABLE": {
        "DIAMETRE": {"required": "C", "rule_required": "C",
                      "_note": "EJA02/Plan=0, HCA02/HCA03=有数据 → 2/4"},
        "MODULO": {"required": "C", "rule_required": "C",
                    "_note": "EJA02=0, HCA02/HCA03/Plan=有数据 → 3/4"},
        "TYPE_FIBRE": {"required": "O", "rule_required": "O",
                        "_note": "4套全部有数据(G657A1/G652) → 按方法论判O"},
        "TYPE_PROP": {"required": "O", "rule_required": "O",
                       "_note": "4套全部 CONSTRUCTION → 按方法论判O"},
        "COMMENT": {"required": "N", "rule_required": "N",
                     "_note": "4套全部 NULL"},
    },
    # ===== PTECH =====
    "PTECH": {
        "HAUTEUR_APPUI": {"required": "N", "rule_required": "N",
                           "_note": "4套全部 =0 → 全占位值"},
        "EFFORT_APPUI": {"required": "N", "rule_required": "N",
                          "_note": "4套全部 =0 → 全占位值"},
        "NB_BOITIERS": {"required": "C", "rule_required": "C",
                         "_note": "EJA02=0, HCA02/HCA03/Plan=有数据 → 3/4"},
        "COMMENT": {"required": "N", "rule_required": "N",
                     "_note": "4套全部 NULL"},
    },
    # ===== SITE =====
    "SITE": {
        "REF_PRODUIT": {"required": "C", "rule_required": "C",
                         "_note": "EJA02=NA, HCA02/HCA03/Plan=有数据 → 3/4"},
        "COMMENT": {"required": "N", "rule_required": "N",
                     "_note": "4套全部 NULL"},
    },
    # ===== INFRASTRUCTURE =====
    "INFRASTRUCTURE": {
        "COMMENT": {"required": "N", "rule_required": "N",
                     "_note": "仅 EJA02=PAR RACCORDEMENT, 其余 NULL"},
    },
    # ===== ZNRO =====
    "ZNRO": {
        "COMMENT": {"required": "N", "rule_required": "N",
                     "_note": "4套全部 NULL"},
    },
    # ===== ZPM =====
    "ZPM": {
        "COMMENT": {"required": "N", "rule_required": "N",
                     "_note": "4套全部 NULL"},
    },
}


def apply_required_corrections(layer_fields: dict) -> dict:
    """基于 REQUIRED_CORRECTIONS 校正 layer_fields.json"""
    result = copy.deepcopy(layer_fields)
    for layer_name, field_corrections in REQUIRED_CORRECTIONS.items():
        if layer_name not in result:
            continue
        fields = result[layer_name]["fields"]
        for field_name, correction in field_corrections.items():
            matched = False
            for f in fields:
                if f["name"] == field_name:
                    f["required"] = correction["required"]
                    if "rule_required" in correction:
                        f["rule_required"] = correction["rule_required"]
                    # 追加校正来源注释
                    f["_source"] = "corrected_by_4dataset_consensus"
                    matched = True
                    break
            if not matched:
                print(f"  ⚠ 字段 {layer_name}.{field_name} 在 layer_fields.json 中未找到，跳过")
    return result


# ============================================================
# 第二部分：字段名别名映射（SHP截断→标准全名）
# ============================================================
# 数据来源：EJA02—MRJ02 Sheet 各层「字段名称检查」行
# 格式：实际SHP名 → 标准全名（xlsx 原表字段名）

COMPREHENSIVE_ALIASES = {
    "_meta": {
        "说明": "Shapefile 10字符字段名截断/缩写 → xlsx标准字段全名。来源：有问题字段校对.xlsx EJA02—MRJ02 Sheet 逐层核查。跨层通用映射(如PROPRIETAI→PROPRIETAIRE)只列一次。",
        "来源": "data/reference/field_specs/有问题字段校对.xlsx",
        "version": "2026-07-27",
        "注意": "ADRESSE→ADRESSSE 是 SHP 截断去掉了末尾 S，不是拼写纠正；xlsx 标准字段名本身含双S(ADRESSSE)，此为赛方原样"
    },

    # ── 跨层通用（所有图层共用） ──
    "PROPRIETAI": "PROPRIETAIRE",
    "GESTIONNAI": "GESTIONNAIRE",
    "CODE_POSTA": "CODE_POSTAL",

    # ── BOITE ──
    "TYPE_STRUC": "TYPE_STRUCTURE",
    "NB_LOGEMEN": "NB_LOGEMENT",
    "NB_FIBRE_U": "NB_FIBRE_UTIL",
    "NB_CASSETTI": "NB_CASSETTES_MAX",
    "CABLE_AMON": "CABLE_AMONT",
    "NE_CASSETTE": "NB_CASSETTES_MAX",

    # ── CABLE ──
    "REF_PRODUI": "REF_PRODUIT",
    "NB_FIBRE_D": "NB_FIBRE_DISP",
    "NB_FIBRE_U": "NB_FIBRE_UTIL",  # 与BOITE共用

    # ── INFRASTRUCTURE ──
    "COMPOSITIO": "COMPOSITION",

    # ── PTECH ──
    "HAUTEUR_AP": "HAUTEUR_APPUI",
    "EFFORT_APP": "EFFORT_APPUI",
    "NB_BOITIER": "NB_BOITIERS",
    "ADRESSE": "ADRESSSE",

    # ── SITE ──
    "CODE_POSE": "CODE_POSTAL",

    # ── IMB ──
    "NUMERO_VOI": "NUMERO_VOIE",
    "TYPE_BATIM": "TYPE_BATIMENT",
    "TYPE_CLIEN": "TYPE_CLIENT",
    "RACCORDEM": "RACCORDEMENT",
    "RACCORDEME": "RACCORDEMENT",
    "COL_MONTAN": "COLONNE_MONTANTE",
    "SOUS_SOL_C": "SOUS_SOL_COMMUN",
    "NOM_BATIME": "NOM_BATIMENT",
    "COMPLEME_1": "COMPLEMENT_VOIE",
    "NUM_GESTIO": "NUM_GESTION",
    "COMPL_VOIE": "COMPLEMENT_VOIE",
    "COMPL_NUM": "COMPLEMENT_NUM",
    "BPE_CODE": "BPE_CODE",  # xlsx标准写BPF_CODE(疑似笔误)，4套成品统一用BPE_CODE
}


# ============================================================
# 第三部分：实际值域（从 4 套成品观测）
# ============================================================
# 数据来源：图表 Sheet 中「实际字段」列的值
# 用途：校验规则参考、值域码表补全

OBSERVED_VALUE_DOMAINS = {
    "_meta": {
        "说明": "4套摩洛哥成品GIS(EJA02-MRJ02/HCA02/HCA03/Plan_de_récolement)中各字段实际观测到的值。用于校验规则参考和值域码表补全。",
        "来源": "data/reference/field_specs/有问题字段校对.xlsx 图表 Sheet",
        "version": "2026-07-27",
        "口径": "仅收录有明确值文本的字段；标注'有数据'但未给具体值的字段不在此列"
    },

    "IMB": {
        "TYPE_BATIMENT": {"values": ["IMMEUBLE", "IMMEUBLE COLLECTIF"],
                          "note": "总表无此字段，但4套成品全部填充"},
        "SOUS_SOL": {"values": ["NON"],
                     "note": "4套统一为NON"},
        "SOUS_SOL_COMMUN": {"values": ["NON", "0"],
                            "note": "3套NON + 1套0，无实际数据"},
        "GESTION": {"values": ["NA", "NR"],
                    "note": "全占位值，无实际管理人信息"},
        "NUMERO_VOIE": {"values": ["0"],
                        "note": "EJA02/Plan为0"},
        "NB_LOC_PRO": {"values": ["0"],
                       "note": "EJA02/HCA02/HCA03为0"},
        "COMMENT": {"values": ["NULL"],
                    "note": "4套全部NULL"},
    },

    "BOITE": {
        "TYPE_STRUCTURE": {"values": ["DISTRIBUTION"],
                           "note": "4套全部DISTRIBUTION"},
        "NB_LOGEMENT": {"values": ["0"],
                        "note": "HCA03/Plan为0"},
        "NB_SPLICES": {"values": ["0"],
                       "note": "EJA02/HCA02/Plan为0"},
        "NB_FIBRE_UTIL": {"values": ["0"],
                          "note": "HCA03为0"},
        "ADRESSSE": {"values": ["NA"],
                     "note": "EJA02/Plan为NA"},
        "COMMENT": {"values": ["NULL"],
                    "note": "4套全部NULL"},
    },

    "CABLE": {
        "TYPE_FIBRE": {"values": ["G657A1", "G652"],
                       "note": "EJA02=G657A1, 其余G652"},
        "TYPE_PROP": {"values": ["CONSTRUCTION"],
                      "note": "4套全部CONSTRUCTION"},
        "DIAMETRE": {"values": ["0"],
                     "note": "EJA02/Plan为0"},
        "MODULO": {"values": ["0"],
                   "note": "EJA02为0"},
        "COMMENT": {"values": ["NULL"],
                    "note": "4套全部NULL"},
    },

    "PTECH": {
        "HAUTEUR_APPUI": {"values": ["0"],
                          "note": "4套全部0"},
        "TYPE_APPUI": {"values": ["NA"],
                       "note": "EJA02/Plan为NA"},
        "EFFORT_APPUI": {"values": ["0"],
                         "note": "4套全部0"},
        "NB_BOITIERS": {"values": ["0"],
                        "note": "EJA02为0"},
        "ADRESSSE": {"values": ["NA"],
                     "note": "EJA02/Plan为NA"},
        "COMMENT": {"values": ["NULL"],
                    "note": "4套全部NULL"},
    },

    "SITE": {
        "REF_PRODUIT": {"values": ["NA"],
                        "note": "EJA02为NA"},
        "ADRESSSE": {"values": ["NA"],
                     "note": "EJA02/Plan为NA"},
        "COMMENT": {"values": ["NULL"],
                    "note": "4套全部NULL"},
    },

    "INFRASTRUCTURE": {
        "COMMENT": {"values": ["PAR RACCORDEMENT", "NULL"],
                    "note": "仅EJA02有值PAR RACCORDEMENT，其余NULL"},
    },

    "ZNRO": {
        "COMMENT": {"values": ["NULL"],
                    "note": "4套全部NULL"},
    },

    "ZPM": {
        "COMMENT": {"values": ["NULL"],
                    "note": "4套全部NULL"},
    },
}


# ============================================================
# 第四部分：逐层字段名清单（按 xlsx 标准）
# ============================================================
# 用于校验 layer_fields.json 是否遗漏字段
# 来源：图表 Sheet 各层字段列表

STANDARD_FIELD_LISTS = {
    "IMB": [
        "CODE", "REF_PLAQUE", "REGION", "PROVINCE", "VILLE", "COMMUNE",
        "CODE_POSTAL", "NUMERO_VOIE", "TYPE_VOIE", "CODE_VOIE",
        "TYPE_BATIMENT", "TYPE_CLIENT", "NB_LOC_RES", "NB_LOC_PRO",
        "NB_LOC_TOT", "RACCORDEMENT", "STATUT", "NB_ETAGE",
        "COL_MONTANTE", "SOUS_SOL", "SOUS_SOL_COMMUN", "BPE_CODE",
        "X", "Y", "COMMENT",
        # 附表有但总表没有的
        "QUARTIER", "COMPLEMENT_NUM", "COMPLEMENT_VOIE",
        "NOM_VOIE", "NOM_BATIMENT", "GESTION", "NUM_GESTIONNAIRE",
    ],
    "BOITE": [
        "CODE", "CODE_PTC", "REF_PLAQUE", "REF_NRO", "REF_PM",
        "TYPE", "TYPE_STRUCTURE", "MODE_POSE", "CAPACITE",
        "NB_LOGEMENT", "NB_SPLICES", "NB_FIBRE_UTIL",
        "FABRIQUANT", "REF_BPE", "NB_CASSETTES_MAX", "CABLE_AMONT",
        "STATUT", "PROPRIETAIRE", "GESTIONNAIRE",
        "ADRESSSE", "VILLE", "CODE_POSTAL", "X", "Y", "COMMENT",
    ],
    "CABLE": [
        "CODE", "NOM", "REF_PLAQUE", "REF_NRO", "REF_PM",
        "CODE_INFRA", "ORIGINE", "EXTREMITE", "TYPE_CABLE",
        "DIAMETRE", "MODE_POSE", "CAPACITE", "MODULO",
        "FABRIQUANT", "REF_PRODUIT", "TYPE_FIBRE",
        "NB_FIBRE_UTIL", "NB_FIBRE_DISP", "STATUT",
        "PROPRIETAIRE", "GESTIONNAIRE", "TYPE_PROP", "LONGUEUR", "COMMENT",
    ],
    "PTECH": [
        "CODE", "NOM", "REF_PLAQUE", "TYPE", "NATURE",
        "HAUTEUR_APPUI", "TYPE_APPUI", "EFFORT_APPUI", "NB_BOITIERS",
        "STATUT", "PROPRIETAIRE", "GESTIONNAIRE",
        "ADRESSSE", "VILLE", "CODE_POSTAL", "X", "Y", "COMMENT",
    ],
    "INFRASTRUCTURE": [
        "CODE", "NOM", "REF_PLAQUE", "ORIGINE", "EXTREMITE",
        "COMPOSITION", "TYPE", "TYPE_LOG", "STATUT",
        "PROPRIETAIRE", "GESTIONNAIRE", "LONGUEUR", "COMMENT",
    ],
    "ZPM": [
        "CODE", "REF_PLAQUE", "REF_NRO", "REF_SRO",
        "STATUT", "NB_PRISES", "COMMENT",
    ],
    "ZNRO": [
        "CODE", "REF_PLAQUE", "REF_NRO", "STATUT", "NB_PRISES", "COMMENT",
    ],
    "SITE": [
        "CODE", "REF_PLAQUE", "REF_NRO", "TYPE",
        "FABRIQUANT", "REF_PRODUIT", "MODE_POSE", "STATUT",
        "PROPRIETAIRE", "GESTIONNAIRE", "ADRESSSE",
        "COMMUNE", "CODE_POSTAL", "X", "Y", "COMMENT",
    ],
}


# ============================================================
# 主流程
# ============================================================

def main():
    # 1. 读取现有 layer_fields.json
    lf_path = CONFIG_DIR / "layer_fields.json"
    with open(lf_path, "r", encoding="utf-8") as f:
        layer_fields = json.load(f)

    # 2. 更新 _meta
    layer_fields["_meta"]["version"] = "2026-07-27"
    layer_fields["_meta"]["corrected_by"] = "有问题字段校对.xlsx 4套成品横向对比"
    layer_fields["_meta"]["required_methodology"] = (
        "O=4套成品全部有数据; C=部分有数据; N=4套全部为0/NULL/NA/NON等占位值"
    )

    # 3. 应用 required/rule_required 校正
    layer_fields = apply_required_corrections(layer_fields)

    # 4. 写回 layer_fields.json
    output = json.dumps(layer_fields, ensure_ascii=False, indent=2)
    with open(lf_path, "w", encoding="utf-8") as f:
        f.write(output)
    print(f"✅ layer_fields.json 已更新 ({lf_path})")

    # 5. 写 field_truncation_aliases.json
    alias_path = CONFIG_DIR / "field_truncation_aliases.json"
    alias_output = json.dumps(COMPREHENSIVE_ALIASES, ensure_ascii=False, indent=2)
    with open(alias_path, "w", encoding="utf-8") as f:
        f.write(alias_output)
    print(f"✅ field_truncation_aliases.json 已更新 ({alias_path})")

    # 6. 写 value_domains_observed.json
    vd_path = CONFIG_DIR / "value_domains_observed.json"
    vd_output = json.dumps(OBSERVED_VALUE_DOMAINS, ensure_ascii=False, indent=2)
    with open(vd_path, "w", encoding="utf-8") as f:
        f.write(vd_output)
    print(f"✅ value_domains_observed.json 已生成 ({vd_path})")

    # 7. 校验：检查 layer_fields.json 是否遗漏标准字段
    print("\n── 字段遗漏检查 ──")
    all_ok = True
    for layer_name, std_fields in STANDARD_FIELD_LISTS.items():
        if layer_name not in layer_fields:
            print(f"  ⚠ {layer_name}: 整个图层不存在于 layer_fields.json")
            continue
        our_fields = {f["name"] for f in layer_fields[layer_name]["fields"]}
        missing = [f for f in std_fields if f not in our_fields]
        extra = our_fields - set(std_fields)
        if missing:
            print(f"  ⚠ {layer_name}: 缺少标准字段 {missing}")
            all_ok = False
        if extra:
            # 过滤掉系统字段(X/Y 等坐标类不算遗漏)
            meaningful_extra = [f for f in extra if f not in ("X", "Y")]
            # IMB 的 CODE_VOIE 在 xlsx 中有但实际数据分散在 COMPL_VOIE/COMPLEMENT_NUM
            known_issues = {
                "IMB": {"CODE_VOIE": "xlsx标准字段，但4套成品实际分布在COMPL_VOIE/COMPLEMENT_NUM字段中"},
            }
            for f in meaningful_extra:
                note = known_issues.get(layer_name, {}).get(f, "")
                if note:
                    print(f"  ℹ {layer_name}.{f}: {note}")
    if all_ok:
        print("  ✅ 所有图层字段与xlsx标准一致")

    # 8. 打印校正摘要
    print("\n── required 校正摘要 ──")
    total_changes = 0
    for layer_name, corrections in REQUIRED_CORRECTIONS.items():
        for field_name, correction in corrections.items():
            total_changes += 1
            print(f"  {layer_name}.{field_name}: → {correction['required']} ({correction.get('_note', '')})")
    print(f"  共 {total_changes} 个字段校正")


if __name__ == "__main__":
    main()