# 阅读03｜科研文献逐段翻译（`paper-translation-ledger`）

本 Skill 面向科研文献指定章节、页码或全文的精准翻译任务，用于交付流畅可读的目标语连续译稿、可逐段回溯原文定位的双语对照稿、术语依据与确定性核验记录。

## 目录结构

- `SKILL.md`：Skill 主入口，定义完整工作流、术语/事实锁定、语义复核、异常处理与交付规范。
- `workflow.md`：紧凑操作速查卡，汇总常用命令、字段映射与格式导出要点。
- `scripts/`：纯 Python 3.9+ 标准库脚本，提供原文建表（`inventory.py` / `jats.py`）、锁定与审计（`ledger.py` / `decimal_forms.py` / `decision_language.py` / `logic_language.py`）、长文分批（`batches.py`）、TMX 复用（`memory.py`）、原版式导出与预览（`publish_word.py` / `render_word.py` / `publish_text.py`）及契约核验（`case_output.py` / `check_result.py`）。
- `examples/`：原创双段接口示例与故障注入自检（`demo.py`），以及离线分批与翻译记忆复用练习（`reuse.md`）。

## 运行环境与依赖

- **基础运行**：Python 3.9 及以上版本（核心脚本仅依赖标准库，无需外部模型 API 密钥）。
- **PDF 原文提取与扫描页渲染**：Poppler（`pdftotext`、`pdftoppm`）或 Python 包 `pdfminer.six`。
- **Word 版式预览**：LibreOffice（`soffice`/`libreoffice`）或 Windows 环境下的 Microsoft Word（需可选包 `pywin32`）。

## 快速运行最小示例

进入包含 `SKILL.md` 的目录，指定一个**空目录**作为输出位置运行（本示例为原创接口演示，不代表正式案例结果）：

```bash
python3 examples/demo.py --out demo-run
```

运行后查看 `demo-run/bilingual.md`（逐段原译对照）、`demo-run/translation.md`（目标语连续稿）与 `demo-run/audit.json`（校验报告）。示例会自动验证段落覆盖、数值归属、公式与引文保护、以及语义复核标记。

## 职责边界与说明

处理真实论文时，实际翻译、术语选定与语义核验由调用本 Skill 的 Agent 或译者完成，脚本负责原文定位建表、保护标记回填、确定性审计与原版式导出。遇到无文字层扫描件、图片型公式或不支持的 Office Math 结构时，脚本会显式写入 `source_issue` 以提示人工核查。详细流程与限制见 `SKILL.md`。
