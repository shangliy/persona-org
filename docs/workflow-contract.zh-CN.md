# Loop 与 Retrospect 的执行验证

这是一条可选的流程约定。需要复盘的项目使用下面的写法，并用同一条测试检查声明和执行记录。示例见 [loop_retrospect.org.py](../examples/loop_retrospect.org.py)，完整离线测试见 [test_workflow_contract.py](../tests/test_workflow_contract.py)。

```python
delivery = Sequence(name="delivery", human_gate=["APPROVE"], steps=[
    Loop(max_rounds=2, stop_on=["APPROVE"], steps=[
        author.handoff(reads=["decisions"]),
        reviewer.blind_review(reads=[page]),
    ]),
    Retrospect(),
])
```

## 两个断言

在已安装项目依赖的本分支根目录中运行以下命令。测试会创建临时项目，使用固定的角色回执和模拟人工决定。调度、编译、审批校验与复盘都使用真实代码。

```sh
PYTHONPATH=src python -m pytest -q tests/test_workflow_contract.py tests/test_workflow_cli.py
```

对已经编译好的项目，先检查计划，宿主完成任务与审批后再检查执行。检查成功返回 0，缺少声明、尚未完成或证据不匹配返回非零。两个命令都不派单。

```sh
porg --workspace "$PROJECT" validate --workflow plan --json
porg --workspace "$PROJECT" validate --workflow run --json
```

| 何时检查 | 通过条件 |
|---|---|
| 派单前 | org.py 声明有界 Loop 与退出条件，Sequence 末尾只有一次 Retrospect()。编译出的步骤、顺序、分组、循环边界和人工审批条件与声明一致 |
| 每次恢复 | 宿主使用 run --resume。未完成的批次等待回执。需要审批时暂停。审核未通过只重做循环内步骤 |
| 收尾 | 最后一批满足退出条件，所有前置审批已完成。核对制品任务包、决策、实际角色、协议、执行顺序与唯一任务号后调用 GrowthDirector.reflect |
| 验收 | 检查点已经完成且复盘状态为 REFLECTED。复盘输入摘要与当前工作区的记录匹配。缺失、重复、乱序、改写或过期都无法通过 |

### 盲审看过哪一版

对带有显式 Retrospect 的 Sequence，收尾和重新验收时按文件核对最近一轮盲审输入。显式声明读取的制品必须出现在任务包里。同轮多位评审看到的同一制品必须一致。文件缺失、空白或已换版时不能通过。换回原版后可以复核，保留新版则需要新的评审。历史回执保留。

[跨进程测试](../tests/test_workflow_cli.py)用固定回执执行五轮。首轮要求修改，次轮作者能看到建议。每次 CLI 调用重新启动进程，检查重复回执、审批、恢复、账本、复盘和换版。该流程不测评审判断质量。

### 异常与恢复

- 没有客观信号时，GrowthDirector 会跳过复盘。此时流程返回 RETROSPECT_NEEDS_EVIDENCE。应等真实结果出现，再用原有 outcome 接口记录结果，随后恢复。无需为满足用例编造反馈。
- 达到轮数上限、被否决或人工审核未通过时，流程没有到达末尾。Retrospect() 是成功路径上的收尾步骤。本版未定义失败后的自动复盘。
- 复盘中断且结果未知时，保留意图并返回 RECONCILE_REQUIRED。先核对原记录。重复恢复已完成的流程只复核证据，不重复创建提案。
- 工作区使用默认 .team 目录。检查点在 .team/sequence.json，复盘记录和待审提案位于 .team/retrospect/。不会自动批准提案或给个人经验卡打分。工作区里的任务包和决策账本必须保留。
- 普通 Loop 与原有 run --loop 行为保持兼容。只有显式写入 Retrospect() 的 Sequence 使用新的收尾规则。在持续集成中显式运行两项验证，防止有人删掉复盘声明后静默退回普通流程。

验证依赖同一工作区内可信的本地文件，能发现记录不一致。它不证明制品质量、反馈真实性、复盘结论正确性或跨任务学习效果。需要后续独立评审的提案继续保持待审。
