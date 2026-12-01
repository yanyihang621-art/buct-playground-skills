# 阅读03｜文献翻译

本目录为可追溯科研文献翻译 Skill，入口文件为 `SKILL.md`，中间数据格式与接口示例见 `references/output-format.md`。

标准执行顺序为：`prepare_source.py` → Agent 维护术语表并逐句翻译 → `audit_translation.py` → `render_bilingual.py`。脚本基于 Python 3.8+ 标准库实现；PDF 提取需在 `PATH` 中配备 `pdftotext`（或可用 PyMuPDF 回退）。每次提取须使用新的空输出目录；审计后若修改了任意输入文件，须重新审计再行渲染。

运行 `python tests/test_translation.py` 可复现文本提取、句级审计、双语渲染及负例检查；测试自动通过不代表已完成人工语义认证。

实际题目背景、提交说明与本地验证记录均保存在提交目录之外的同题文件夹中，包内不包含任何正式案例答案。
