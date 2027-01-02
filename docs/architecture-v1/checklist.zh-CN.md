# Architecture v1.0 设计核对表

[设计原文](../ARCHITECTURE_V1.zh-CN.md) · [开发轨迹](README.md) · [操作手册](operations.zh-CN.md)

**首次核对版本 `1ddf5a7`，尚未整体验收。** 后续版本 `64b4cf7` 已接入[统一恢复、回执与项目反馈](operations.zh-CN.md#从同一个入口恢复)。以下表格保留修复前的核查结果。 目前能分别演示组队、五轮执行、权限边界、复盘和经验试用。还没有一条用同一份真实计划串起这些环节、最后由独立人员验收的记录。下表把用户最初的 README 请求作为贯穿案例。

## 先看同一句请求会发生什么

在同一份本地人才池的副本上，按[五类输入](../../benchmarks/organization/cases.json)的中文目标预览，README 使用完整原句“@porg 优化这个 repo 的 README”。没有确认、派工或调用模型。人数按已分配的角色统计，职责按 `status --coverage` 中的记录统计，同一角色可以负责多个阶段。

| 任务 | 路线 | 已配角色 | 职责 | 从预览能判断什么 |
|---|---|---:|---:|---|
| porg 改进组织与分工 | dev_cycle | 5 | 5 | 修复前 4 个角色、3 项职责。现在调研、盲审、架构、工程、QA 都进入计划。盲审在工程修改之前 |
| README | readme_studio | 18 | 23 | 7 个阶段，停在确认标准。23 项均为 `host_unverified`，不能推断任何成员已执行 |
| 写论文 | paper_iteration | 3 | 3 | 学生岗位绑定 `stu_paper`，仍需核实主张与实验依据 |
| AutoResearch | experiment_cycle | 3 | 3 | 同一岗位绑定 `auto_researcher`，仍需实际复验 |
| GTM | gtm_cycle | 3 | 3 | 主路线列出三项职责。组队表另报 `market_scout` 未匹配，不能视为全部就绪 |

首次检查见事件 285、287，修复后重测见事件 290。五次预览的独立验收均为 `unverified`。这五个输入已经用于开发，不适合充当未见测试题。

## 逐章核对

| 设计约定 | 目前最强的证据 | 还缺什么 |
|---|---|---|
| 01 同等资源下的独立验收率 | [历史运行](runs.json)保留了失败与人工撤销。此次没有新增独立评审 | 五类新任务、预先固定的资源与验收标准、独立结果。当前比率未测量 |
| 02 Person、Skill、Workflow、Team | [团队三方合并](../../tests/test_team_lineage.py)和[经验版本](../../tests/test_lesson_versions.py)覆盖本地差异、撤销、隔离与权限变动 | 继承限兼容且尚未执行的团队。共享方法能否让设计者和评审者各自改善，仍需真实任务 |
| 03 Organizer 与 Leader 分工 | [交接、接手、授权与撤权](../../tests/test_organization.py)有测试，验证工作区 V 有实际交接记录。[双交付路线](../../tests/test_delivery_artifacts.py)区分代码与轨迹 | 普通模板不一定有这套交接。需从原始请求追到 Organizer 的组队决定、Leader 的修复决定与交付后反馈 |
| 03 人才、偏好与授权 | [组队](../../tests/test_unified_staffing.py)区分漏排步骤和无人匹配。项目偏好有冲突检查。建议不能扩权 | 目前靠有限规则识别目标。缺人、缺方法、交接丢信息三种原因还需对照验证 |
| 04 计划与长期运行 | [五轮 CLI 测试](../../tests/test_workflow_cli.py)启动独立进程，真实写入检查点、回执、账本与复盘。另有[五次实际尝试](README.md#v-的五次尝试究竟改变了什么) | CLI 测试的判断和人工批准是固定输入。真实五次尝试只换过一次工程制品。普通计划和显式 Sequence 仍是不同入口，唤醒由宿主负责 |
| 04 否决与纠错 | [否决证据](../../tests/test_veto_evidence.py)、[人工审批与换版](../../tests/test_workflow_contract.py)可重放。最新修复拒绝过期、空白、缺失或同轮版本不一致的盲审输入 | 仅显式 Retrospect 工作流新增此项换版检查。普通路线仍需证明最后一版交付物送过独立复核。反例是否成立需要判断 |
| 04 跨队协作 | [本地交接](../../tests/test_loop_and_handoff.py)和[检查点](../../tests/test_checkpoints.py)覆盖重复通知、撤权、依赖失效及有限挑战 | 需在两个真实工作区同时运行，验证总预算、失联恢复和上游换版后的选择性重验 |
| 05 周期复盘与进化 | [经验提案与试用](../../src/persona_org/lessons.py)支持四类归属。[周期复盘](../../tests/test_consolidation.py)验证去重、负迁移与撤回 | 需证明下一任务实际使用指定版本、独立复验后才回流、反证出现可回退。当前不能据此宣称通用自动进化 |
| 06 内核与迁移 | [职责对账](../../tests/test_delivery_coverage.py)能检查派单、回执和制品。原开发项目保留 23 次执行，早期缺冻结计划，返回 `unknown_plan` | 不能事后补写原始计划。README 的证据文件可核查，仍缺把宿主执行者、当时任务包与下游决定逐项绑定的证据 |

## 优化怎样发生

先从一个具体失误判断应该改哪一层。此次“改进 porg 组织与分工”已经有研究员可用，第一版计划却没安排调研，QA 也只在名单里。调整了两个组队入口共用的目标识别规则，用相同目标和人才池重跑，职责从 3 项变为 5 项。文档小改仍走短流程。这里验证的是漏项得到修正，交付质量尚未测量。

另一个失误发生在收尾。换掉已通过盲审的 README，原实现仍返回完成。现在用评审收到的文件摘要核对当前文件。恢复原版本可以重新核验，保留新版本则需重新评审。这个修正属于 Workflow 的验收规则。

## 下一次验收怎么做

按设计第六章的顺序，先完成一条 README 路线，再扩大到其他任务。

1. **计划与执行对账。** 冻结本次团队、职责和验收条件。调研未交时显示未执行，已有对照表但没有下游决定引用时显示影响未知。删回执、调换顺序或替换制品后均不能保持原验收结论。
2. **授权和运行。** 由 Organizer 留下方案与备选，Leader 接手。出现退回时用具体依据修复。重启不重复派工、扣费或复盘。若明确要求五轮，每轮写明要回答的问题、新证据和决定。达到上限仍未通过就保留失败。
3. **验收和回流。** 让未接触项目的读者在最终版本上解释产品并完成首次操作，由用户判断视觉风格。把结果关联到具体决定，先只在项目内试用。用另一项未见任务核对效果后，才考虑更新共享经验。

### 离线复查

在安装了开发依赖的仓库根目录执行。测试使用临时目录，无需模型或真实项目执行额度。

```bash
PYTHONPATH=src python3.12 -m pytest -q -s tests/test_workflow_cli.py
PYTHONPATH=src python3.12 -m pytest -q tests/test_unified_staffing.py tests/test_readme_first_response.py tests/test_readme_studio.py tests/test_workflow_contract.py tests/test_delivery_coverage.py tests/test_delivery_artifacts.py tests/test_organization.py tests/test_checkpoints.py tests/test_team_lineage.py tests/test_lesson_versions.py tests/test_consolidation.py
python3.12 docs/architecture-v1/verify.py docs/architecture-v1 --public
```
