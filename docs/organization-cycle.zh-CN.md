# 从任务轨迹到定期组织复盘

## 先跑一次

在仓库根目录执行。示例在临时目录中创建自己的成员和项目，结束时丢弃演示数据。

```bash
PYTHONPATH=src python examples/organization_cycle.py
```

演示使用真实的组队、归档、回执校验和停用逻辑。任务结果与评审回答为固定测试输入。前四条只记录，第五条触发全历史复盘。两个项目都漏掉调研，产生一条候选。采纳后再次组队，调研排到第一步。第六条提出反例，显式停用恢复原行为，历史仍可回查。

## 组织约定

默认按已确认的目标交付。团队可主动提出遗漏、机会和替代方案。自行设立和执行新项目需要另行授权，本试验没有开启该能力。

- Organizer 负责组队、计划与交接，在最终结果中学习组队经验。
- Team Leader 在授权内代替用户作部分决定，Workflow 管执行次序。用户偏好不扩大授权。
- 评审独立于作者。日常积累允许重复，定期对照成败、合并重复问题，必要时撤销过时经验。
- 以上是设计边界。当前实现复用现有组队函数、软件团队、盲审和 GrowthDirector。首个可运行的改动是为明确的 porg 组织任务增加前置调研，尚未自动创建 Organizer、Team Leader 或 Human Profile。

## 两种节奏

在目标分支安装的 porg 上运行以下命令，也可在仓库根目录用 `PYTHONPATH=src python -m persona_org.cli` 替换 `porg`。按需指定 `PERSONA_ORG_HOME`，隔离不同组织的规则与档案。

```bash
# 归档指定的可信工作区，或直接包含这些项目的父目录。可多次给出 --root。
porg evolve consolidate --root ./projects --every 5
# 只分析已存档的全部记录，不要求原工作区仍存在
porg evolve consolidate
porg evolve consolidate --trajectory PROJECT_ID

# 如需持续观察，在已有 watch 进程上显式启用。--once 可以只扫描一次。
porg evolve watch --root ./projects --consolidate-every 5 --once
```

每次调用先收集，再按距上次报告新增的结果数判断是否分析。手动分析也会重置计数。5 是示例阈值，不代表质量标准。watch 保留原有项目复盘行为。只想归档时使用 consolidate。任何一次采纳都需要显式操作，自动批准个人记忆不会采纳组队规则。

所有项目都会统计已归档的记录、结果、裁决和开销。`recurring_issues` 按空白与大小写归一后相等的失败描述或漏项分组，保留每个结果的 ID。它可以暴露重复失败，不能从相关性断定谁有责任。

## 把一次漏配变成可撤销的试验

仅在确有证据时记录。以下两个标签分别说明归因假设与可匹配的主题。

```bash
porg --workspace ./projects/alpha evolve outcome --result fail \
  --summary '组队计划没有调研步骤，导致候选设计缺少对照' \
  --tags 'staffing:missing-research,topic:组织自优化' --no-reflect
porg evolve consolidate --root ./projects
```

| 报告状态 | 解释 |
|---|---|
| observe | 没有两个不同项目的支持。一次任务反复失败仍然只算一个项目 |
| review | 至少两个项目记录了遗漏，允许申请独立复核 |
| investigate | 有反例，例如同主题未设调研仍通过 |
| keep | 试验正在生效，目前没有对应反例 |
| review_withdrawal | 出现反例，需判断是否停用 |
| inactive | 已驳回该版本，或该主题的试验已停用 |

只有记录结果时已有软件开发计划、主题确实出现在目标中、未设置调研职责也未配员的明确失败才计作支持。计划有岗位却无人可用单列为 `missing_candidate`。旧记录缺少当时计划时只进入汇总，不推测归因。建议保留同主题成功记录，并用 `staffing:excess-research` 标记证据充分的过度调研。

为 review 使用已确认、已配员的独立软件评审工作区。把命令中的 ID 换成报告中的候选 id。在决定前先同步所有相关项目。评审针对已归档证据，系统不会自动发现尚未扫描的工作区变化。

```bash
porg --workspace ./assessment evolve consolidate --review ID
# 仅将返回的 prompt.md 交给隔离的只读评审，按现有契约提交真实回执
porg --workspace ./assessment ingest --run-id RUN_ID --response response.json --model-family FAMILY
# 只在获得有效同意回执、决定试用时执行
porg --workspace ./assessment evolve consolidate --adopt ID
```

不采纳时用 `porg evolve consolidate --reject ID`。采纳后仅在同一组织的组队入口使用，限定为明确指向 porg 的主题短语。已运行的工作流不会自动重写。归档反例后，报告中的新 id 可能改变，撤销应使用 `active` 字段给出的原 ID，运行 `porg evolve consolidate --withdraw ACTIVE_ID`。撤销不删除证据，也不会停用内置规则。首版对撤销的主题保留停用状态。

## 保存边界

本地 SQLite 档案在 `$PERSONA_ORG_HOME/growth/trajectory.sqlite3`，未设置时使用 `~/.persona-org/growth`。同一组织按项目 ID 统计，给不同任务分配不同的项目 ID，避免同名合并。归档包括扫描时可见的目标、验收条件、分工、计划、序列检查点、决策、目标确认、预算和结果。报告与审核动作另行保存。历史回查按收录顺序返回，原始时间戳保存在记录内。

不会复制凭据配置、私有记忆、原始提示、聊天全文或工作区中的所有文件。两次扫描之间已被覆盖的快照无法补回。结果和决策中仍可能含敏感内容，只扫描可信目录，避免公开原始档案。本地收据以文件与本机操作者可信为前提。职责隔离和摘要核对不能证明两个操作者在现实中独立。

首版只支持提出、复核和停用一种调研规则。现有 Person 卡片、Skill、Workflow 和 Team 的全局清理仍需单独评估。后续应在未见任务上比较启用与停用时的独立验收、成本与误配率。
