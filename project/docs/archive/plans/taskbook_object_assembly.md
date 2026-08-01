# 对象组装（P1）：FDT/FAT 符号聚合

> 关联：[auto_rate_improvement_plan_v2.md](./auto_rate_improvement_plan_v2.md) §3 共同前置
> 预估：2 天（半天看数据 + 1 天实现 + 半天集成和回归）

---

## 为什么要做

印尼 FDT STRUCTURE 和 FAT SP 图层的每个符号在 CAD 里由多条图元拼成——一个 INSERT 块 + 几条轮廓短线 + 一两行文字标注。当前 pipeline 把这堆图元**全部当成独立的业务要素**输出，一个 FDT 箱子变成 20 个"箱体"要素。

后果：
- BOITE 层要素数膨胀（虚高）
- A/B 路径发现的 1805 条短线候选里，大量是符号内部线，不是独立的网络线——候选池被污染
- 抽检时要人肉判断"这条短线是符号零件还是真实光缆"，浪费标注人力

组装后：一个 FDT 符号 = 一个业务对象，内部短线标为 `component`，不进入 GIS 输出。

---

## 做什么

### 第一批只做两个图层

| 图层 | 文件 |
|---|---|
| `FDT STRUCTURE` | 印尼 Gorontalo |
| `FAT SP` | 印尼 Gorontalo |

BOM/PBO、Core/Line 泛名层后面再做。

### 算法思路

1. 取出这两个图层的所有 CADPrimitive
2. 对同层内图元做 **DBSCAN 空间聚类**（`eps=5m`，一个 FDT 符号的组件不会超过 5 米远；具体等看了数据再调）
3. 每个 cluster = 一个对象
4. cluster 内长度 < 3m 的 LineString 标为 component
5. 选一个代表几何：优先 cluster 里面积最大的 Polygon，其次 INSERT 插入点，都没有就凸包质心

### 新建/修改的文件

| 文件 | 动作 | 内容 |
|---|---|---|
| `cad2gis/models.py` | 加一个类 | `AssembledObject` dataclass（object_id、source_handles、representative_geom、component_handles、layer） |
| `cad2gis/object_assembler.py` | **新建** | `assemble(primitives, target_layers, eps)` → 返回对象列表 |
| `cad2gis/context.py` | 加一行 | `assembled_objects: list = []` |
| `cad2gis/pipeline.py` | 加一个 stage | `_stage2c_assemble_objects`，插在 stage2（预处理）和 stage3（语义映射）之间 |
| `tests/test_object_assembler.py` | **新建** | ≥6 条测试 |

### 不改的东西

语义映射逻辑不变——它还是按 handle 一条一条分类。只是在构建 GISFeature（stage5a）时，如果 handle 在 component_handles 集合里，就跳过不生成要素。

---

## 怎么验收

### 第一步：先看原始数据（拿到任务后立刻做）

跑 pipeline 打印 FDT/FAT 图层的统计，搞清楚：
- 这两个图层各有多少条图元
- 分别是哪些几何类型（Point/LineString/Polygon）
- 有没有 INSERT（`block_name` 非空）
- 如果有 INSERT，block_name 叫什么

命令：
```bash
.venv/Scripts/python.exe -c "
from cad2gis.config import AppConfig
from cad2gis.pipeline import Pipeline
from collections import Counter
cfg = AppConfig().load()
ctx = Pipeline(cfg).run(
    'data/cad_input/APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO.dwg',
    'data/output/_asm_base', output_format='gpkg')
fdts = [p for p in ctx.cleaned_primitives
        if 'FDT' in (p.layer or '').upper() or 'FAT' in (p.layer or '').upper()]
print(f'总数: {len(fdts)}')
print(f'按图层: {dict(Counter(p.layer for p in fdts))}')
print(f'按几何: {dict(Counter(p.geometry_type_name for p in fdts))}')
print(f'按类型: {dict(Counter(p.entity_type for p in fdts))}')
ins = [p for p in fdts if p.block_name]
print(f'INSERT: {len(ins)}, block_name: {dict(Counter(p.block_name for p in ins))}')
"
```

### 第二步：实现 + 测试

```bash
.venv/Scripts/python.exe -m pytest tests/test_object_assembler.py -v
```
≥6 条测试全部通过。

### 第三步：集成跑印尼

跑 pipeline 后：
- `ctx.assembled_objects` 列表非空
- BOITE（4103011）要素数**比第一步的基线减少**（符号组件被合并了）
- 输出中没有任何 handle 属于 component

### 第四步：摩洛哥回归

跑摩洛哥 AGA 文件 → `ctx.assembled_objects` 为空（没有 FDT 图层）→ GIS 要素数与当前基线一致。
全量测试 `pytest tests/ -v` 全绿，passed 数 ≥ 389。

---

## 风险和注意事项

| 风险 | 怎么应对 |
|---|---|
| eps=5m 太大/太小 | 第一步看数据时根据符号实际尺寸调整 |
| FDT 符号不是空间聚集而是散开的 | 可能要先按 INSERT 分组而非纯聚类——第一步看了数据再定 |
| 3m 的 component 阈值不适用 | 看了实际短线长度分布再调 |
| 印尼没有参考 GIS | 无法验证"对象是否组装对了"，只能看数量是否合理缩减 |

- 只许改上面列出的 5 个文件，不顺手重构其他模块
- 不新增 pip 依赖（shapely 已有 DBSCAN）
- commit 在 `develop/0-basic-environment`，message 中文
