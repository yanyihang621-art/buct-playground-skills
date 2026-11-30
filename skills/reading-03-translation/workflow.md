# 文献翻译操作速查

本页为紧凑执行卡；完整环境要求、异常标注、对象数值绑定、长文分批（`batches.py`）、TMX 复用（`memory.py`）与双段演示见 [完整流程](SKILL.md)。

先读取 `/input/case.json`、`task.md` 与原稿，明确翻译方向、页码或章节范围、图表是否纳入、目标读者及指定交付格式。译文须符合目标语学术表达，同时忠实保留作者论证顺序、否定对象、断言程度、术语义项与引文；同时交付独立的连续阅读稿与可逐段回查的对齐稿及术语依据。

## 核心四步命令

在 Skill 根目录执行（若在其他目录运行，将 `scripts/` 替换为 `/skills/weekly-skill/scripts/`），并将示例文件名替换为当前案例的实际材料：

```sh
python3 scripts/inventory.py /input/article.docx --case-id CASE_ID --target zh-CN --out /app/work/source.json
python3 scripts/ledger.py prepare /app/work/source.json --out /app/output
# 对照 ledger.json，将实际译文与语义复核依据填入 /app/output/draft.json
python3 scripts/ledger.py audit --out /app/output
```

## 关键操作要点

- **原文清单（`inventory.py`）**：单份 PDF 可用 `--pages 3:5` 限定物理页范围；出版方 JATS XML、DOCX、Markdown 与纯文本均可直接建表，JATS 范围含参考文献时加 `--references`。先核对段落、图注与表格首尾，合并或剔除误分片段并保留原定位；多篇材料自动以文件哈希区分。
- **术语与小数格式**：在清单顶层 `glossary` 中录入真正影响译法的核心术语，按原文首次定义选定首选译名，一词多义时用 `only_ids` 限定段号。若译文需切换小数符号（如英文小数点转法文小数逗号），在对应原段添加 `decimal_forms`，例如 `[{"source":"0.90","target":"0,90","source_decimal":".","target_decimal":","}]`（同值多次出现时补 `start` 指定原字符起点；公式、文献号与版本号按原件保留）。
- **逐段翻译与反核**：参照 `masked` 填写完整目标语句，将原有保护标记 `⟦...⟧` 各保留恰好一次。先理清“谁对谁、在何条件下发生什么”，再顺畅调整目标语语序；逐项核对数值与单位、上句主语、否定范围、“相关 / 可能 / 已证明”的断言差别，以及表内大小写符号与量级指数。
- **产物检查**：`translation.md` 为连续译稿，`bilingual.md` 与 `bilingual.json` 为原译对齐稿，`audit.json` 列出全部待复核段落。逐项检查表头、脚注、公式与跨段衔接，并抽读首段、转折段与结论。题目要求保留的逐字异语引文在对应段补填 `verbatim_reason`；尚未消解的歧义保留原文并标明影响。

## 契约绑定与格式导出

- **绑定 `result.json`（`case_output.py`）**：正式交付须保留原 `case_id` 及 `output_contract` 的全部实际字段。可用字段映射文件直接引用成品，例如：
  ```json
  {"edition":{"manuscript":{"$text":"translation.md"},"aligned_passages":{"$json":"bilingual.json#/segments"}}}
  ```
  键名与其他字段按原题契约调整，随后运行：
  ```sh
  python3 scripts/case_output.py --case /input/case.json --result /app/output/result.json --map /app/work/fields.json
  ```
- **Word 原版式导出与预览（DOCX 原件）**：在 `audit` 后执行 `publish_word.py` 生成可编辑译稿（需要逐段双语时将 `--mode` 改为 `parallel`），并用 `render_word.py` 渲染预览逐页复查单位、合并单元格与原稿脚注：
  ```sh
  python3 scripts/publish_word.py /input/article.docx --ledger-dir /app/output --mode target --out /app/output/translated.docx
  python3 scripts/render_word.py /app/output/translated.docx --out /app/output/proof --page 1
  ```
- **Markdown / 纯文本原位导出**：原件为 `.md` 或 `.txt` 时，可在 `audit` 后运行：
  ```sh
  python3 scripts/publish_text.py /input/article.md --ledger-dir /app/output --out /app/output/translated.md
  ```
