# 长文分批与整段翻译记忆复用练习

本离线练习基于随附的两段原创仪器测量示例，演示如何导出已审校段落为 TMX 1.4 记忆库、对新项目生成带上下文的翻译批次，并在确认后安全复用完全相同的整段译文。实际翻译科研论文时，仅在内容、语种与学科语境均一致的情况下才可复用历史译文。

## 1. 生成已审样本、导出 TMX 并准备新批次

在 Skill 根目录执行，确保 `work/` 为空目录（若用于正式提交，请勿将练习产生的 `work/` 留在 Skill 目录内）：

```sh
python3 examples/demo.py --out work/reviewed
python3 scripts/memory.py export work/reviewed work/checked.tmx --from-lang en --to-lang zh-CN
python3 scripts/ledger.py prepare work/reviewed/inventory.json --out work/new
python3 scripts/batches.py prepare work/new --out work/worksheets --words 12 --context 1
python3 scripts/memory.py suggest work/new work/checked.tmx --from-lang en --to-lang zh-CN
```

先打开 `work/worksheets/batch-001.json` 检查工作表结构：其中 `segments` 列出本批待译原文、定位与保护符，`context_before` 与 `context_after` 提供同文件内的只读前后文。再打开 `work/new/memory-review.json`，逐条确认候选译文的术语与使用场景是否适用于新项目。

## 2. 确认后回填记忆并运行审计

确认候选适用后，追加 `--apply` 将唯一且保护符可无歧义恢复的整段候选写入空段草稿，随后执行审计：

```sh
python3 scripts/memory.py suggest work/new work/checked.tmx --from-lang en --to-lang zh-CN --apply
python3 scripts/ledger.py audit --out work/new
```

回填说明：
- 保护标记会随候选译文自动恢复，已有非空译文始终保留，不会被覆盖。
- 若同一原句在 TMX 中存在多个不同译法，脚本不会自动应用，而是全部列在 `memory-review.json` 供译者结合当前语境抉择。
- 如需手写或改写译文，可编辑对应工作表中的 `segments`，再用 `python3 scripts/batches.py merge work/new <批次文件.json>` 合回草稿并重跑全篇审计。

## 3. 补写本轮语义复核并确认通过

复用段落不会沿用旧项目的语义审阅记录，因此本例首次运行 `audit` 会返回退出码 `2`，并报告两条 `semantic_review_pending`（提示高风险语句尚待本轮核实）。

打开 `work/new/draft.json`：
1. 核对第一条中 `12.0 mV` 与 `3.0 mV` 各自所属组别及 `only` 的限定对象，写入该段 `review`；
2. 核对第二条中 `may` 的推测语气与 `does not establish` 的否定范围，写入该段 `review`。

保存后再次执行 `python3 scripts/ledger.py audit --out work/new`，确认返回码为 `0`（`status=checked`）。最后打开 `work/new/translation.md` 通读连续译稿，并在 `work/new/bilingual.json` 中按段号回查原文与定位。
