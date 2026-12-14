# AGENTS.md

Repo-wide operating notes for agents working in this repository.

## Agent skills

### Issue tracker

Issues and specs live as GitHub issues in `wozhendeshifwa/shiyanpigai`, managed through the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

The five canonical triage roles use the default label strings (`needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`) with no overrides. See `docs/agents/triage-labels.md`.

### Domain docs

The layout is single-context: one `CONTEXT.md` at the repo root, with architecture decisions in `docs/adr/`. See `docs/agents/domain.md`.

## Domain documentation maintenance

- When updating ADRs, review existing ADRs for redundancy and currency, and prefer concise documentation. Delete ADRs that are no longer valid or have been superseded, or clearly mark them deprecated so they are not treated as active constraints.
- When updating the glossary (`CONTEXT.md` here, or `GLOSSARY.md` in any letter case), check whether existing entries are domain concepts, remove duplicate or redundant content, and move non-domain material to a suitable document to keep the glossary focused.

## 实验报告批改

批改《计算机网络》实验报告（PDF 评分、批改意见、成绩单）前先读 `docs/grading/lab-reports.md`；批改完跑 `python scripts/verify_batch.py`（参数见该文档）。

学生姓名、学号、成绩只留在本机 `%USERPROFILE%\Documents\计网实验批改\`。本仓库是公开仓库，这些数据一律不要提交。
