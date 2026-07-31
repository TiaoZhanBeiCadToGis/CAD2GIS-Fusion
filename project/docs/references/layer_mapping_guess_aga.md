# 摩洛哥 AGA 图层名猜测映射(对照验证)

> 2026-07-22。凭语义把赛方 DWG 原始 CAD 层名猜测映射到项目标准 8 层,**未验证**(无配对数据),仅供对照。待赛方配对数据验证后,确认的规则再合并到 `config/layer_mapping.csv`。

## 背景

摩洛哥 AGA DWG 输出 40 个原始 CAD 层名(BOM/Slimbox/FDT/ADSS Cable...),与项目标准 8 层(IMB/SITE/BOITE/CABLE/PTECH/INFRASTRUCTURE/ZNRO/ZPM)失配。`layer_mapping.csv` 无 BOM→BOITE 等规则,输出 fallback 到原始层名。

本表凭**法语 FTTH 术语 + 几何类型 + 要素数**猜一版映射,用 `scripts/remap_layers_demo.py` 重新合并已输出的 40 层为标准 8 层,输出到 `data/output/AGA_guess/`(与原 `data/output/AGA/` 并存,不覆盖)。

## 猜测依据总表

| 原始层 | 几何 | n | →标准层 | 置信 | 依据 |
|---|---|---|---|---|---|
| Slimbox / 12fo / 24fo | Point | 76 | BOITE | 高 | Slimbox=法国 FTTH 紧凑分光箱(分光盒) |
| FDT | Point | 2 | BOITE | 高 | FDT=Fiber Distribution Terminal 光纤配线终端 |
| FAT | Point | 2 | BOITE | 高 | FAT=Fiber Access Terminal 光纤接入终端(分纤箱) |
| FSC | Point | 1 | BOITE | 高 | FSC=Fiber Splice Closure 光纤熔接盒 |
| 144C/72C New Closure | Point | 19 | BOITE | 高 | Closure=接头盒,144C/72C=芯数 |
| Blackbox | Point | 1 | BOITE | 中 | 黑盒设备箱,可能 BOITE 或 SITE |
| OLT | Point | 1 | SITE | 高 | OLT=Optical Line Terminal 光线路终端(Site 设备) |
| FTTS site | Point | 1 | SITE | 高 | FTTS=Fiber To The Site 站点 |
| CH IAM / CH INWI | Point | 2 | PTECH | 中 | CH=Chamber 人井,IAM/INWI=运营商名;人井归技术点 |
| New Duct | Point | 1 | PTECH | 低 | Duct 通常是管道(线),但此处几何 Point→手孔/入孔 |
| MICRO CABLE xFO / Facade | Line | 78 | CABLE | 高 | 微缆,FO=Fiber 光纤,xFO=芯数 |
| LOOSE CABLE 144FO | Line | 1 | CABLE | 高 | 松套光缆 |
| ADSS Cable xFO | Line | 3 | CABLE | 高 | ADSS=全介质自承式光缆 |
| Cable existing | Line | 1 | CABLE | 高 | 现有光缆 |
| 1 way / 1x2 way Flat Type 16_12 | Line | 2 | CABLE | 中 | Flat Type=扁平光缆规格 |
| Aiguillage | Line | 1 | CABLE | 低 | 法语"分流/道岔",光缆分流段;也可能是 INFRASTRUCTURE |
| Steel Pipe | Line | 1 | INFRASTRUCTURE | 高 | 钢管(管道类) |
| GC EXISTING / TRADITIONNELLE | Line | 2 | INFRASTRUCTURE | 中 | GC=Génie Civil 土建(法语);也可能是现有光缆 |
| Blockage | Line | 1 | INFRASTRUCTURE | 低 | 封堵(管道封堵) |
| facade | Line | 1 | INFRASTRUCTURE | 低 | 立面敷设段;也可能是 CABLE(沿墙光缆) |
| **BOM** | Unknown | 288 | UNCLASSIFIED | 低 | 语义不明,几何兜底成机房面(4303013),288 个大头;可能是 Borne 标记/建筑轮廓,待定 |
| BOEDER | Unknown | 152 | UNCLASSIFIED | 低 | 可能是 BORDER 边框拼写;非网络要素 |
| outline | Line | 57 | UNCLASSIFIED | 低 | 轮廓线,制图要素非网络要素 |
| 0 | Unknown | 43 | UNCLASSIFIED | 低 | CAD 默认图层杂项 |
| COMPASS | Point | 1 | UNCLASSIFIED | 低 | 指南针制图符号 |

## 猜测后的分布

`data/output/AGA_guess/`(739 要素,与原输出一致):

| 标准层 | 要素数 | 来源原始层 |
|---|---|---|
| SITE | 2 | FTTS site, OLT |
| BOITE | 101 | Slimbox/FDT/FAT/FSC/Closure/Blackbox(9 个原始层) |
| CABLE | 87 | MICRO/LOOSE/ADSS Cable + Flat Type + Aiguillage(16 个原始层) |
| PTECH | 3 | CH IAM, CH INWI, New Duct |
| INFRASTRUCTURE | 5 | Steel Pipe, GC, Blockage, facade |
| UNCLASSIFIED | 541 | BOM, BOEDER, outline, 0, COMPASS(待定/制图) |

## 与原输出对照

| | 原输出 `AGA/` | 猜测后 `AGA_guess/` |
|---|---|---|
| 层数 | 40(原始 CAD 层名) | 6 标准 + UNCLASSIFIED |
| 组织 | shapefile/+gpkg/(每层一组) | shapefile/+gpkg/(标准层一组) |
| 要素总数 | 739 | 739(一致,只重分组) |
| 可读性 | 几十个乱名 shp | 8 层清晰,贴近 golden |
| 验证状态 | 机制正确,层名失配 | **未验证**(猜测,无配对数据) |

## 关键不确定点(需配对数据验证)

1. **BOM(288 个,大头)**:语义最不明。几何兜底成机房面(4303013),可能是建筑轮廓或标记点。若 BOM 是建筑→IMB,则 IMB 层应含这 288 个。**这是最大未解项**。
2. **BOEDER(152)**:若是 BORDER 边框则应剔除(制图);若是网络要素则需归类。
3. **GC(土建 vs 光缆)**:法语 Génie Civil=土建→INFRASTRUCTURE,但 GC 也可能指 Ground Cable→CABLE。
4. **facade / Aiguillage**:中低置信,敷设方式/分流段归类有歧义。
5. **New Duct**:管道通常是线,此处是 Point,可能是手孔(PTECH)或数据错误。

## 限制声明

- 本猜测**无配对数据验证**,猜错率不可知。BOM/BOEDER 占 440/739=60%,若猜错影响极大。
- UNCLASSIFIED 541 个(73%)未归类,因语义不明硬归会错。待赛方配对数据(DWG+成品对照)看赛方怎么映射 BOM→? 再补准确规则。
- 验证方法:拿到赛方同工程成品后,对比成品 IMB/SITE/... 各层的要素坐标,与本猜测的 BOITE/CABLE/... 坐标做空间对齐,算匹配率即知猜测准确度。

## 复现

```bash
# 先跑出原 40 层输出(若已有 AGA/ 可跳过)
python -m cad2gis -i "data/cad_input/AGA-Al Baraka TR2-含坐标系.dwg" -o "data/output/AGA" -f gpkg

# 凭猜测映射重分组到 AGA_guess/(不覆盖 AGA/)
python scripts/remap_layers_demo.py "data/output/AGA/gpkg/AGA-Al Baraka TR2-含坐标系.gpkg"
```

脚本 `scripts/remap_layers_demo.py` 的 `GUESS_MAP` 字典即本表猜测,改字典即可调猜测规则。
