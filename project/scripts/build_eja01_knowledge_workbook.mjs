import fs from "node:fs/promises";
import path from "node:path";
import { pathToFileURL } from "node:url";


const [baselineArg, scenariosArg, outputArg, qaArg] = process.argv.slice(2);
if (!baselineArg || !scenariosArg || !outputArg) {
  console.error("usage: build_eja01_knowledge_workbook.mjs BASELINE_JSON SCENARIOS_JSON OUTPUT_XLSX [QA_DIR]");
  process.exit(2);
}

const defaultModule = path.join(
  process.env.USERPROFILE || "C:/Users/ssss",
  ".cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/@oai/artifact-tool/dist/artifact_tool.mjs",
);
const artifactModulePath = process.env.OAI_ARTIFACT_TOOL_MODULE || defaultModule;
const { SpreadsheetFile, Workbook } = await import(pathToFileURL(artifactModulePath).href);

const baseline = JSON.parse(await fs.readFile(baselineArg, "utf8"));
const scenarios = JSON.parse(await fs.readFile(scenariosArg, "utf8"));
const outputPath = path.resolve(outputArg);
const qaDir = path.resolve(qaArg || "project/.tmp/eja01_workbook_qa");

const workbook = Workbook.create();
const fontFamily = "Microsoft YaHei";
const titleFill = "#111827";
const headerFill = "#1F4E78";
const borderColor = "#D9E2F3";

function stringify(value) {
  if (value === null || value === undefined) return "";
  if (Array.isArray(value)) return value.map(stringify).join("；");
  if (typeof value === "object") return JSON.stringify(value, null, 0);
  return value;
}

function colLetter(index) {
  let value = index + 1;
  let result = "";
  while (value > 0) {
    const remainder = (value - 1) % 26;
    result = String.fromCharCode(65 + remainder) + result;
    value = Math.floor((value - 1) / 26);
  }
  return result;
}

function addEvidenceSheet(name, title, headers, rows, tableName, widths) {
  const sheet = workbook.worksheets.add(name);
  sheet.showGridLines = false;
  sheet.tabColor = headerFill;
  const lastColumn = colLetter(headers.length - 1);
  sheet.mergeCells(`A1:${lastColumn}1`);
  sheet.getRange("A1").values = [[title]];
  sheet.getRange(`A1:${lastColumn}1`).format = {
    fill: titleFill,
    font: { name: fontFamily, bold: true, color: "#FFFFFF", size: 15 },
    verticalAlignment: "center",
  };
  sheet.getRange(`A1:${lastColumn}1`).format.rowHeight = 28;
  sheet.getRange(`A2:${lastColumn}2`).values = [headers];
  if (rows.length) {
    sheet.getRangeByIndexes(2, 0, rows.length, headers.length).values = rows.map((row) => row.map(stringify));
  }
  const lastRow = rows.length + 2;
  const used = sheet.getRange(`A2:${lastColumn}${lastRow}`);
  used.format.font = { name: fontFamily, size: 10 };
  used.format.verticalAlignment = "center";
  used.format.wrapText = true;
  used.format.borders = { preset: "all", style: "thin", color: borderColor };
  sheet.getRange(`A2:${lastColumn}2`).format = {
    fill: headerFill,
    font: { name: fontFamily, bold: true, color: "#FFFFFF", size: 10 },
    verticalAlignment: "center",
    wrapText: true,
    borders: { preset: "all", style: "thin", color: borderColor },
  };
  sheet.getRange(`A2:${lastColumn}2`).format.rowHeight = 26;
  const table = sheet.tables.add(`A2:${lastColumn}${lastRow}`, true, tableName);
  table.style = "TableStyleMedium2";
  table.showBandedRows = true;
  table.showFilterButton = true;
  sheet.freezePanes.freezeRows(2);
  widths.forEach((width, index) => {
    sheet.getRangeByIndexes(0, index, lastRow, 1).format.columnWidth = width;
  });
  sheet.getRange(`A3:${lastColumn}${lastRow}`).format.autofitRows();
  return sheet;
}

const files = baseline.source_manifest.files.map((item) => {
  const relative = item.relative_path;
  let role = "源文件";
  if (relative.includes("场勘设计图")) role = "场勘 GIS";
  else if (relative.includes("完整设计图")) role = "完整设计 GIS";
  else if (relative.endsWith(".xlsx")) role = "光纤交付表";
  else if (relative.includes("Plan_de_récolement\\Shape")) role = "完整设计审计副本";
  return [role, path.basename(item.path), item.path, relative, item.size_bytes, item.sha256, "SOURCE_FACT"];
});
addEvidenceSheet(
  "资料清单",
  "EJA01 资料清单与证据指纹",
  ["文件角色", "文件名", "绝对路径", "相对路径", "大小(字节)", "SHA256", "证据状态"],
  files,
  "SourceManifestTable",
  [18, 32, 62, 58, 14, 68, 20],
);

const statRows = [];
for (const [stageKey, stageName] of [["survey", "场勘"], ["design", "完整设计"]]) {
  const stage = baseline.control_totals[stageKey];
  for (const [layer, count] of Object.entries(stage.layers)) {
    const isImb = layer === "IMB";
    statRows.push([
      stageName,
      layer,
      count,
      isImb ? stage.demand.residential : "",
      isImb ? stage.demand.business : "",
      isImb ? stage.demand.total : "",
      isImb ? "需求只在 IMB 行列示，避免重复汇总" : "对象计数",
    ]);
  }
}
addEvidenceSheet(
  "图层统计",
  "EJA01 场勘—完整设计控制总数",
  ["阶段", "图层", "对象数", "住宅需求", "商用需求", "总需求", "说明"],
  statRows,
  "LayerStatsTable",
  [14, 22, 12, 14, 14, 14, 36],
);

const fieldRows = baseline.field_provenance_rules.map((item) => [
  item.rule_id,
  item.layer,
  item.field,
  item.origin_type,
  item.status,
  item.derivation_or_note,
  item.source_reference,
]);
addEvidenceSheet(
  "字段来源",
  "八大 GIS 图层与光纤关联字段来源",
  ["规则ID", "图层/实体", "字段", "主要来源", "证据状态", "推导/限制", "源文件"],
  fieldRows,
  "FieldProvenanceTable",
  [18, 18, 24, 18, 26, 64, 64],
);

const relationRows = baseline.relations.map((item) => [
  item.relation_id,
  item.relation_type,
  item.source_id,
  stringify(item.target_ids),
  item.source_bpe_code || item.ref_pm || "",
  item.imb_total_demand === undefined ? "" : `${item.allocated_demand}/${item.imb_total_demand}`,
  item.rule || "来自 CABLE 端点及承载引用",
  item.status,
  item.source_reference,
]);
addEvidenceSheet(
  "对象关系",
  "需求、设备、线路与承载设施关系",
  ["关系ID", "关系类型", "源对象", "目标对象", "原始引用", "需求/容量", "规则", "证据状态", "源文件"],
  relationRows,
  "ObjectRelationsTable",
  [24, 22, 28, 54, 28, 16, 66, 26, 62],
);

const traceRows = baseline.example_traces.map((item) => [
  item.trace_id,
  item.imb_id,
  item.demand.total,
  `${item.coordinates.x}, ${item.coordinates.y}`,
  stringify(item.pm_ids),
  stringify(item.pbo_ids),
  stringify(item.pbo_capacity),
  stringify(item.bpe_ids),
  stringify(item.cable_ids),
  stringify(item.optical_paths),
  stringify(item.conflict_ids),
]);
addEvidenceSheet(
  "真实案例",
  "三个真实对象：需求—空间—拓扑—容量—纤芯",
  ["案例ID", "IMB", "需求", "坐标", "PM/ZPM", "PBO", "容量与已用", "BPE", "光缆", "纤芯/束管/托盘", "冲突"],
  traceRows,
  "RealTracesTable",
  [18, 24, 10, 28, 22, 40, 62, 36, 62, 80, 28],
);

const conflictRows = baseline.known_conflicts.map((item) => [
  item.conflict_id,
  item.kind,
  item.title,
  stringify(item.object_ids || item.values || item.differences || item.evidence || item.variants),
  item.resolution,
  stringify(item.source_references),
  item.status,
]);
addEvidenceSheet(
  "冲突台账",
  "GIS 与 Excel 不一致及不可直接对应项",
  ["冲突ID", "类型", "标题", "对象/数值", "处理要求", "源文件", "证据状态"],
  conflictRows,
  "ConflictLedgerTable",
  [20, 34, 42, 72, 54, 72, 22],
);

const scenarioRows = scenarios.map((item) => [
  item.scenario_id,
  item.scenario_type,
  item.base_object,
  item.mutation,
  stringify(item.expected_findings),
  item.auto_repair_allowed ? "是" : "否",
  item.status,
  item.source_reference,
]);
addEvidenceSheet(
  "测试场景",
  "基于真实规律的可控测试场景",
  ["场景ID", "类型", "基础对象", "变更方式", "预期发现", "允许自动修复", "证据状态", "源文件"],
  scenarioRows,
  "TestScenariosTable",
  [22, 34, 28, 58, 58, 18, 22, 66],
);

const implementationNotes = {
  "证据优先": "字段级记录 source_reference、status 和推导链。",
  "禁止静默补全": "冲突与未知值进入审查队列，不写回源数据。",
  "IMB-PBO 一对多": "采用独立关联表，不以 IMB.BPE_CODE 作为唯一外键。",
  "拓扑端点完整性": "导入和发布前均校验端点存在性。",
  "承载引用完整性": "校验 CODE_INFRA 外键并报告孤立线路。",
  "容量守恒": "逐层汇总需求、已用和备用，超限即阻断。",
  "逐纤唯一占用": "建立 PM+托盘+束管+纤芯复合唯一约束。",
  "空间与逻辑分层": "GIS 保存空间对象，关联表保存端口/束管/纤芯/熔接。",
  "PM 一致性": "跨 ZPM、BOITE、CABLE、Routes_Optiques 做一致性检查。",
  "版本差异显式化": "保留原字段名并维护版本映射，不覆盖审计证据。",
};
const ruleRows = baseline.reviewed_rules.map((item) => [
  item.rule_id,
  item.name,
  item.description,
  item.status,
  implementationNotes[item.name] || "按规则实现并保存证据。",
]);
addEvidenceSheet(
  "开发规则",
  "智能辅助设计与智能审查开发规则",
  ["规则ID", "规则名称", "规则说明", "证据状态", "开发实现要求"],
  ruleRows,
  "DevelopmentRulesTable",
  [18, 26, 66, 22, 66],
);

workbook.recalculate();
await fs.mkdir(path.dirname(outputPath), { recursive: true });
await fs.mkdir(qaDir, { recursive: true });
for (const sheetName of ["资料清单", "图层统计", "字段来源", "对象关系", "真实案例", "冲突台账", "测试场景", "开发规则"]) {
  const inspection = await workbook.inspect({
    kind: "region,table",
    sheetId: sheetName,
    range: "A1:K8",
    maxChars: 1800,
    tableMaxRows: 5,
    tableMaxCols: 11,
  });
  await fs.writeFile(path.join(qaDir, `${sheetName}-inspect.ndjson`), inspection.ndjson || String(inspection), "utf8");
  const preview = await workbook.render({ sheetName, autoCrop: "all", scale: 0.8, format: "png" });
  await fs.writeFile(path.join(qaDir, `${sheetName}.png`), new Uint8Array(await preview.arrayBuffer()));
}
const output = await SpreadsheetFile.exportXlsx(workbook);
await output.save(outputPath);
// Artifact Tool may emit a large inspect sidecar beside the workbook.  It is
// QA-only output; keep the delivery directory limited to the five public files.
await fs.rm(`${outputPath}.inspect.ndjson`, { force: true });
console.log("wrote EJA01 evidence workbook and eight QA previews");
