# 操作速查：`evidence-linked-paper-notes`

> 本文件为 [SKILL.md](SKILL.md) 的命令行与校验清单速查；完整规范与特殊格式说明见主文档。

## 一、标准执行命令流

在技能根目录（评测环境为 `/skills/weekly-skill`）下使用 **Python 3.9+** 执行：

```sh
# 1. 对单篇或多篇输入建索引（支持 .xml / .nxml / .md / .txt / .pdf）
python3 -B scripts/evidence.py index /input/paper.xml --source-id paper --out /app/work/paper.index.json

# 2. 按索引撰写主张-引文清单 /app/work/evidence.json 后执行核验（可同时传入多个索引）
python3 -B scripts/evidence.py check /app/work/evidence.json /app/work/paper.index.json
```

## 二、`/app/work/evidence.json` 最小清单模板

```json
[
  {
    "id": "N1",
    "claim": "At 25 °C, membrane flux dropped by 12% after 5 min (p < 0.05).",
    "evidence": [
      {
        "source_id": "paper",
        "anchor_id": "p0004",
        "quote": "At 25 °C, the test recorded a 12% decrease after 5 min (p < 0.05)."
      }
    ]
  }
]
```

## 三、交付前自查清单

1. **章节与序顺（对得上）**：笔记按原文真实标题顺序排列，未擅自重排或套用脱离原结构的通用模板；多篇、多格式输入未混淆来源 ID。
2. **条件与分层（留得住）**：实验测量值、作者解释、读者推算与前人转述区分清晰；样本量、对照组、时间点、单位与局限齐全。
3. **锚点与引号（找得回）**：`evidence.py check` 返回 `"status": "pass"`；数值正负号、小数点、百分比、`<=`/`>=` 方向及 JATS 表格脚注归属均已人工二次核对。
4. **合同与边界（用得上）**：`/app/output/result.json` 的 `case_id`、`output_contract` 字段名与类型完全吻合；缺漏、冲突或不可读页面如实写明位置与原因。
