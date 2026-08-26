# 智能设计与自动审查会话资料归档 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将已确认的会话资料归档成可追溯、可搜索、适合普通 Git 推送的证据包，并安全推送到独立远程分支。

**Architecture:** 小型外部资料以原件和只读文本提取版归档；现行正式方案只建立索引；PDF 与 PushPK 只提交脱敏清单。所有文件通过 SHA-256、结构检查和定向 Git 暂存验证。

**Tech Stack:** PowerShell、SHA-256、DOCX/OOXML 只读解析、Markdown、JSON、Git。

**Spec:** `project/docs/superpowers/specs/2026-08-26-intelligent-design-review-session-archive-design.md`

## Global Constraints

- 不归档 `pasted-text.txt` 和独立方向 PNG。
- 不修改来源 DOCX，不生成新的 DOCX。
- 不把 PDF、PushPK 或现场照片原件提交到普通 Git。
- 不记录个人绝对路径或微信账号目录。
- 不暂存其他会话的未跟踪文件。
- 不强制推送。

---

### Task 1: 固定来源与复制原件

**Files:**
- Create: `project/docs/archive/sessions/2026-08-25_2026-08-26_智能设计与自动审查/sources/*`

**Interfaces:**
- Consumes: 五份已确认外部来源文件。
- Produces: 五份字节一致的仓库内原件副本和来源 SHA-256。

- [ ] **Step 1: 核对来源正式副本、大小和 SHA-256**
- [ ] **Step 2: 创建归档目录并复制五份原件**
- [ ] **Step 3: 重新计算归档副本 SHA-256**
- [ ] **Step 4: 验证来源和副本逐文件一致**

### Task 2: 生成 DOCX 可检索文本

**Files:**
- Create: `project/docs/archive/sessions/2026-08-25_2026-08-26_智能设计与自动审查/normalized/QGIS智能辅助设计试验_文本提取.md`
- Create: `project/docs/archive/sessions/2026-08-25_2026-08-26_智能设计与自动审查/normalized/场景B_文本提取.md`
- Create: `project/docs/archive/sessions/2026-08-25_2026-08-26_智能设计与自动审查/normalized/场景C_文本提取.md`
- Create: `project/docs/archive/sessions/2026-08-25_2026-08-26_智能设计与自动审查/normalized/场景D_文本提取.md`

**Interfaces:**
- Consumes: Task 1 的四份 DOCX 副本。
- Produces: 含 `artifact_type`、`authoritative_source` 和 `source_sha256` 的非权威搜索文本。

- [ ] **Step 1: 使用捆绑 Python/OOXML 只读提取段落和表格**
- [ ] **Step 2: 保留段落顺序和表格行列，不重写业务语义**
- [ ] **Step 3: 验证四份 Markdown 非空并包含来源哈希**
- [ ] **Step 4: 搜索个人绝对路径和临时目录痕迹**

### Task 3: 建立清单与会话索引

**Files:**
- Create: `project/docs/archive/sessions/README.md`
- Create: `project/docs/archive/sessions/2026-08-25_2026-08-26_智能设计与自动审查/README.md`
- Create: `project/docs/archive/sessions/2026-08-25_2026-08-26_智能设计与自动审查/manifest.json`
- Create: `project/docs/archive/sessions/2026-08-25_2026-08-26_智能设计与自动审查/external-assets/README.md`
- Create: `project/docs/archive/sessions/2026-08-25_2026-08-26_智能设计与自动审查/external-assets/赛题三设计规范_manifest.json`
- Create: `project/docs/archive/sessions/2026-08-25_2026-08-26_智能设计与自动审查/external-assets/PushPK_manifest.json`
- Modify: `project/docs/README.md`

**Interfaces:**
- Consumes: Task 1 原件哈希、Task 2 提取版、PDF/PushPK 只读盘点、现行正式文档路径。
- Produces: 人工可读索引和机器可读证据清单。

- [ ] **Step 1: 生成五份原件和四份派生文本 manifest 条目**
- [ ] **Step 2: 生成 PDF 清单，不复制 PDF**
- [ ] **Step 3: 生成 PushPK 汇总和关键 GIS 文件清单，不复制工程包**
- [ ] **Step 4: 创建来源—决策—正式文档映射 README**
- [ ] **Step 5: 更新项目文档入口**

### Task 4: 校验、提交和推送

**Files:**
- Include: 本计划和规格中列出的归档、索引、交接文档、设计和计划文件。
- Exclude: 其他所有未跟踪文件。

**Interfaces:**
- Consumes: Tasks 1—3 的完整归档树。
- Produces: 已验证提交和远程 `codex/archive-intelligent-design-review-20260826` 分支。

- [ ] **Step 1: 验证文件集合、SHA-256、JSON、Markdown 围栏和相对链接**
- [ ] **Step 2: 验证排除项、大文件和个人路径没有进入归档**
- [ ] **Step 3: 使用显式路径执行 `git add` 并核对 staged diff**
- [ ] **Step 4: 提交归档资料和子赛题三交接文档**
- [ ] **Step 5: 获取远程最新状态并确认无分叉**
- [ ] **Step 6: 正常推送独立分支，不使用 force**
