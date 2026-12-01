# 阅读 10｜文献总结与结构化笔记（`evidence-linked-paper-notes`）

> 面向科研文献按原文章节顺序提取结构化阅读笔记与文献卡片，为每一项研究发现、定量数值、成立条件和局限保留精确位置锚点与逐字引文，实现科研笔记**对得上、留得住、找得回、用得上**。

---

## 一、目录与组件说明

| 路径 | 用途与说明 |
|---|---|
| [SKILL.md](SKILL.md) | 技能本体：触发场景、三步建索引与核验流程、文献卡片规范、JATS/PDF 注意事项及合成样例 |
| [workflow.md](workflow.md) | 操作速查：`evidence.py index/check` 常用命令、`evidence.json` 模板与交付前四项自查 |
| `scripts/evidence.py` | 确定性建索引与引文校验引擎（Python 3.9+；`index` 子命令解析 JATS XML/Markdown/TXT/PDF 分配 `p0001` 锚点并展开表格行与脚注；`check` 子命令校对锚点、逐字引文及数值/比较符号一致性） |

---

## 二、运行环境与依赖

- **核心环境**：**Python 3.9+**（JATS XML `.xml`/`.nxml`、Markdown `.md`、纯文本 `.txt` 解析以及 `evidence.py check` 仅使用 Python 标准库，零网络依赖）。
- **PDF 提取可选依赖**：
  - 优先使用系统命令行工具 `pdftotext`（`-enc UTF-8`）；
  - 未安装 `pdftotext` 时自动回退至 `pypdf`（`PdfReader` 按物理页提字，并在索引 `warnings` 提醒对照渲染页核实双栏、公式与表格）；
  - 扫描版或疑难版式 PDF 需使用运行环境提供的 PDF 渲染或 OCR 工具复核。

---

## 三、能力边界说明

1. 脚本严格离线运行，不查外网补造题名、DOI 或缺失数值。
2. `evidence.py check` 确定性校对 `source_id`、`anchor_id`、数字边界匹配及比较符/百分比令牌，**跨表格条件合并、脚注呼应归属、因果推论有效性及多栏 PDF 渲染确认仍需结合原始文件人工审定**。
