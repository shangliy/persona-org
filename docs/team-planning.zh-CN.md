# 从目标到团队计划

从本分支运行以下命令，在新目录中预览。配置本地人才库即可匹配成员。没有人才库也能看到职责与缺口。若要完全离线，请取消环境中的 PORG_POOL_REPO 配置。

```bash
PYTHONPATH=src python -m persona_org.cli start "修订论文，复核核心主张" --auto-staff --dest ./paper-preview --budget 0 --json
PYTHONPATH=src python -m persona_org.cli start "AutoResearch 等预算复验" --auto-staff --dest ./experiment-preview --budget 0 --json
```

这两个命令创建工作区、输出计划并等待确认。它们不会执行模型调用。不要为预览传入 `--yes`。

## 如何读配员表

| 字段 | 论文示例 | 自动研究示例 |
|---|---|---|
| 成员 ID，来自人才库 | stu_paper | auto_researcher |
| 人才库中的兼容角色 | phd_student | phd_student |
| 当前项目职责 | 论文主笔 | 实验执行者 |
| 交付物 | 修订稿和证据对照表 | 匿名结果和成本记录 |
| 盲评岗位 | reviewer | pareto_judge |

示例成员来自本地预览。项目启动时先按角色兼容性过滤活跃成员，再用技能、任务相关性和历史校准数据排序。手工指定的成员优先。技能名称只是匹配线索，缺少匹配时建议用小样验证。每个工作区都有自己的 PERSONA.md，规定可见材料、工具和输出格式。相同角色名不会共享项目决策。一个成员跨项目复用时仍可能携带个人经验。

## 如何读计划

- `first_response` 汇总团队、选人依据、缺口、预算、推荐策略和替代条件。CLI 直接显示，宿主也可以读取 JSON。
- `team_plan.workflow.stages` 从实际路由读取顺序和职责。未配员的位置明确保留为空。README Studio 沿用宿主协调的七阶段流程，普通项目使用现有调度器。
- `independent_reviewers` 只计入已配员、只读、匿名且未兼任写入者的评审。它表示分工安排。实际验收仍要查看任务包、回执和制品。
- `round_limit` 限定本次调度轮数。README Studio 使用自身的宿主流程。计划存入 `.team/workflow-proposal.json`。只减少本次轮数可以复用确认。提高轮数或改变路线、人员和验收条件会更新计划摘要，旧确认不能直接授权新计划。
- `alternative` 与 `on_stall` 提供换路建议。当前版本不自动启动额外实验、不自动换人、不发布。计划依据内置任务规则生成，混合目标可显式指定模板或领域。已有项目保留原团队。
- AutoResearch 走 `experiment_cycle`，设计者先制定 PROTOCOL.md，实验者更新 results.json，盲评者只读这两份制品。现有回执协议检查结果发生变化和模型家族隔离。协议内容是否正确、是否等预算、留出集是否真正独立仍需核验。

## 离线回归

```bash
PYTHONPATH=src python -m pytest -q tests/test_team_planning.py tests/test_staffing_plan.py tests/test_readme_first_response.py
```

回归用临时人才库和固定回执，覆盖中英文目标、同一角色按项目选人、显式分配、确认失效和盲评材料隔离。测试不证明成员在真实任务中的表现。
