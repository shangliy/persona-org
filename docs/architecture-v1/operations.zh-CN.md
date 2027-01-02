# Architecture v1.0 本地操作手册

[设计约定](../ARCHITECTURE_V1.zh-CN.md) · [开发记录](README.md) · [脱敏事件](index.jsonl)

`status --coverage` 可以直接读。显式交接、授权、经验试用和恢复由项目选择开启。仓库采用本地可信宿主，调用者提供的 Person ID 是宿主声明。把工作目录交给可任意改写文件的进程也会让它有能力改写账本。不要把这个接口暴露为远程授权服务。

## 从同一个入口恢复

本地候选包 `0.4.0rc1` 只提供 `porg` 命令。项目确认后运行以下命令。未确认时保留原有授权边界。

```bash
porg --workspace ./work run --resume --json
porg --workspace ./work status --coverage --json
```

- 显式 Sequence 按原协议运行。普通调度项目按冻结的主路线派出一个任务包，已有在途任务时返回原运行号。宿主执行后用 `ingest` 提交真实回执，再次恢复。命令本身不调用模型。普通项目并行批次需用显式 Sequence。
- 普通项目的 `OFFER_HANDOVER`、`LEADER_REVIEW`、`AUTHORIZE_PLAN` 分别对应下方的交接、接手、授权。双交付项目先做三项前置工作。Leader 退回时保留原因与建议。在 `REPAIR_REQUIRED` 时由 Leader 决定是否修复。软件、论文、GTM 的新冻结计划在只有前置盲审时增加交付版本复审。旧计划保留当时的职责。
- README Studio 的 `work` 给宿主每人一份任务说明、所需技能、输入文件摘要和输出要求。盲审只传其独立说明和脱敏制品。宿主依据真实运行结果填写 `README_RECEIPTS_REQUIRED` 返回的 `requests`，保留版本与人员字段，补足唯一 `run_id`、贡献 `contribution`、阶段文本文件 `file` 和原文 `quote`。按单项或同阶段数组提交。重复回执无副作用，冲突整批拒绝。换版后从失效阶段重新做。宿主声明无法认证参与者身份。
- `REVIEW_OUTCOME` 或 `README_READY_FOR_REVIEW` 给出当前交付版本 `delivery`。操作者得到真实结论后可调用下方的 `finish`。结果允许 `pass`、`partial` 或 `fail`。记录写入项目内的 `.team/outcomes.jsonl` 和 `.team/organizer-feedback.json`，触发本地复盘。不会替代独立评审、自动采纳经验或发布产物。

```bash
porg --workspace ./work project receipt --request replies.json --json
porg --workspace ./work project finish --delivery "$DELIVERY" --result "$RESULT" --summary "$OBSERVATION" --operator --json
```

## 从项目到实际派工

```bash
porg start '实现 porg 架构并提供独立的开发轨迹' --dest ./work --auto-staff --budget 0 --rounds 5 --json
porg --workspace ./work status --coverage --json
porg --workspace ./work status --next --json
```

查看 `duties` 中实际人选、协议、顺序和当前状态。缺人时先在已批准的人才池中补人，再预览。同一基础角色有多个候选时，附加审查优先匹配所需 Skill。已指定的人选保留。没有历史快照的旧任务显示 `unknown_plan`。计划文件和当时匹配的内容摘要保留在 `.team/plans`。

对 README，宿主提供证据文件，审查命令给出对应的文件摘要和缺失项。下游有效回执引用的文本包含调研表摘要时，`impact` 才会显示 `referenced`。它不能证明读者完成安装。对于调度器执行的任务，核对具体运行号、制品和决策，换序、篡改、过期、未解决的人类确认都有独立状态。只在符合条件的本地记录上显示 `independent_artifact_review`。真人判断单独保留。

## 触发范围与设计依据

| 设计条款 | 新行为 | 反例 |
|---|---|---|
| 第六章第 1 步 | `coverage.py` 以独立的交付义务核对执行 | 删除末项、对调早期步骤、篡改任务包、验收后换制品都不能算完成 |
| 第二章共享与继承 | `lineage.py` 提供版本差异和三方合并 | 源队改动授权时不复制该权限。目标缺角色、已有执行记录、上游改版、冲突未决时拒绝写入 |
| 第三章职责分离 | `staffing.py` 将开发记录独立列为一项交付 | 对简单修复、README、已知错误保留原路线。缺审查人时显式显示空缺 |
| 第四章持续执行 | `checkpoints.py` 保存发出意图、外部 ID、观察和结算 | 失联时不重发，重复回执只记一次，修订后重新验收 |
| 第五章可撤销的经验 | `lessons.py` 分开提案、项目试用、评审与上游采纳 | 不能在提案中附带自己的审批。未验证的跨项目传播被拒绝 |

在软件开发模板中，目标及验收条件同时包含实现或架构任务和明确的开发、执行记录时，启用双交付路线。识别采用有限的中英文规则，未覆盖的表达需要在验收条件里写明确。对于这条路线，先按 `status --next` 指示完成 Organizer、调研和 Leader 计划评审三个只读步骤。确认评审有真实回执再执行下文的交接。grant 后第一项是工程实施。仅在改组时再次请求 Organizer。

## 两份交付如何分别核验

新建的软件双交付计划在 `requirements` 声明工程产出与各自的检查人。只交付普通代码补丁的项目不需要准备额外文件。旧计划不会自动取得新检查的通过记录。

| 工程工作区中的文件 | 检查者收到的输入 | 要验证的事情 |
|---|---|---|
| `changes.diff` | 代码盲审与产品审查的 `diff` | 代码行为与原始目标 |
| `test_report.txt` | QA 的 `test_report` | 测试结论和未解除的失败 |
| `development-trace.md` | 轨迹核查者的 `development_trace` | 人员、版本、尝试、修正和仍待确认的判断 |

工程回执之前，先把这三份可共享的快照保存到工作区。轨迹摘要须去掉凭据、私人记忆、原始提示与能暴露作者的内容，原始档案只保存在有权限的本地目录中。审查完成后继续追加的历史另存，保留送审版本。

查看 `status --coverage --json` 的 `required_inputs`、`required_outputs`、`inputs` 和 `artifacts`。没有交付、内容为空、把补丁原样复制成轨迹，或评审包缺少指定输入，都会得到 `missing_evidence`。审后换版产生 `stale`。在正式交接的流程中两者都会要求修复。只有输入与工程回执相符，且原有独立性和验收检查也满足，才可能通过制品审查。

文件摘要只能证明评审包包含指定版本。轨迹是否完整、内容是否真实仍需核对原始记录。详见[交付物与回执的专项测试](../../tests/test_delivery_artifacts.py)。

## 交接与授权

在已确认目标、已激活的项目内，逐次保存下方每一行 JSON 为单独的请求文件。替换计划摘要、真实负责人、截止时间和允许采用的方法。用户仍决定权限边界。只有掌握实际授权的宿主可传 `--operator`。C 模式需要用户明确给出目标队、委托动作、汇报对象、有效期与总预算，普通 grant 使用 A 模式。建议可用 `suggest` 提出，不改变权限。

```jsonl
{"action":"offer","actor":"pa_lead","leader":"arch_dev","revision":"REV","unknowns":["跨任务迁移"],"reason":"按两个交付物建立验收计划"}
{"action":"accept","actor":"arch_dev","revision":"REV","reason":"接手本地实现和验收"}
{"action":"grant","actor":"operator","revision":"REV","methods":["primary","alternative"],"expires":"REPLACE_WITH_ISO_8601_TIMESTAMP_WITH_TIMEZONE"}
```

```bash
porg --workspace ./work project govern --request offer.json
porg --workspace ./work project govern --request accept.json
porg --workspace ./work project govern --request grant.json --operator
porg --workspace ./work project govern
porg --workspace ./work status --next --json
```

Leader 用 `return` 退回计划时，必须提供 `reason` 和非空的 `suggestions` 列表。授权后，按下一步给出的 `bundle` 命令派工。匿名任务只向无历史、只读的独立执行者提供生成的 prompt.md。把原始 JSON 原样交给 `ingest`，记录真实模型家族。兼任或同家族豁免不能证明独立。一次否决会阻止后置任务，Leader 用 `repair` 从写入步骤重做，保留被替代的回执，达到计划轮次上限后停止。改变目标、人员、合同或预算需要重新核对授权。

当两条同等优先级的偏好相互矛盾时，非匿名执行者只会看到有争议的字段名。对此项有依赖的工作应先澄清。冲突值和依据留在项目记录里。偏好不能扩大授权。

## 恢复与协作

| 动作 | 可验证行为 |
|---|---|
| `reserve` | 宿主调用外部服务前登记唯一 key、输出、amount、deadline 和理由。返回待对账状态。重复登记同一 key 绝不构成再次提交的许可 |
| `observe`、`complete` | 先查询实际作业，再报告 remote_id、进展，最后提供 artifact 摘要和 spent。相同结算只记一次 |
| `checkpoint`、`challenge` | 记录 evidence 摘要、blocker 和 next_check。连续两次重复触发独立反证，反证后仍重复则升级。持续产生观测的外部等待单列 |
| `switch`、`repair` | 只在已有方法内换路。修复保留原否决。检查在途任务和总预算 |
| `revoke`、`reconcile`、`close` | 显式撤权后阻止新执行。对原外部工作，操作员仍能依据实际回单结清费用。撤权后的在途回执保存在本地隔离区，操作员核实副作用后以 retire_run 结清请求，不能作为已验收产物。记录最终原因、未核实项与累计费用 |
| `delegate`、`delivered`、`take`、`submit`、`verify` | C 模式下的本地委托状态。也可退回、争议或使依赖失效。接收方和独立验收者分开。宿主负责使用原有 handoff 传递获准内容、核对回单、执行额度和期限 |
| `invalidate` | 暂停引用错误上游版本的工作，保留无依赖的其他交付物 |

[工作示例](../../tests/test_checkpoints.py)展示完整的请求字段。长期唤醒由宿主负责。外部服务必须提供可查询的请求号。本地账本不能原子地控制外部系统，未知结果时应查证，避免再次付费。已声明的 Sequence 继续使用 [持久化执行入口](../durable-sequence.zh-CN.md)。普通项目按检查点推进，不自动编译任意工作流。

### 已确认取消的外部作业

先凭原始请求号向服务方核实。只有明确取消且实际费用为零的外部预约，才由操作员用 `reconcile` 和 `--operator` 提交 `outcome="cancelled"`、原 `key`、`external_receipt`、证据 SHA-256 `artifact`、`spent=0` 和 `reason`。仅仅超时或收到零金额账单都不能证明已取消。普通 `reconcile` 会把记录结清为 `reconciled`，不能事后改写结算。

Leader 用新 `key` 执行 `reserve`，把 `replaces` 设为旧请求号，保留相同的 `deliverable` 和 `depends`。新请求仍须满足额度和期限。旧记录和证据会保留，系统自动关联新旧请求。替代作业完成前仍不能验收。取消和完成各记一次，重放相同回执不会重复扣除运行次数。见[重启与替代测试](../../tests/test_delivery_artifacts.py)。

## 继承与经验

```bash
porg --workspace ./work project inherit --base ./base
porg --workspace ./work project inherit --base ./base --apply VERSION
```

只在同名、兼容且没有实际执行记录的团队上操作。第一次先核对本地与上游的差异。后续按基础快照、本地与上游三方比较。冲突路径逐一指定 `--keep` 或 `--take`。合并范围限使命、职责名单和工作路线，复用本地角色合同。升级后重做计划确认。Person 固定为项目本地身份和技能声明，不复制私人记忆、挂载或历史权限。外部 Skill 内容漂移会中止旧委托。

`propose` 引用本地决策记录，标明归属、预期作用、反例和复核次数。经 Leader 的 `trial` 决定后，适用的非匿名任务会带入方法和版本号。撤回使用 `withdraw`。跨项目推广要求独立评审明确引用提案版本，提供同模型、同预算、未见案例的配对记录，另由上游批准 `promote`。其他项目自行 `pin`，同一归属有冲突时逐项确认替换，`retire` 停止继续分发。这里传播的是方法建议。权限、裁决标准和可执行流程修改需要单独升级。配对数据的真实性由可信宿主核对。

周期复盘使用 [现有归档器](../../src/persona_org/consolidation.py)，将治理事件按项目、版本和方法状态归档。归档保留摘要，完整私有记录保留在各工作区。没有原始记录的旧项目仍会有未知项。

## 核查入口

```bash
python3.12 -m pytest -q tests/test_delivery_coverage.py tests/test_organization.py tests/test_checkpoints.py tests/test_lesson_versions.py tests/test_team_lineage.py tests/test_paired_trial.py
python3.12 docs/architecture-v1/verify.py docs/architecture-v1 --public
```

实验使用本地 Ollama。新运行必须选一个空输出目录，保留原始登记。复核时按具体提交检出对应版本的实验脚本。第一批与第二批规则不同，不可把两个批次合并成同一个指标。

## 项目额度怎么读

在项目目录执行 `porg status --next --json`，对照 `PROJECT.yaml` 的 `budget` 和 `.team/budget_ledger.jsonl`。三个上限分别约束执行次数、计入账本的令牌和外部费用。它们仅用于本地项目调度，不能用来推断个人账户余额。

- `max_iterations` 限制记入项目账本的执行次数。一次团队迭代可包含多次角色执行。退回补证的原回答和更正回答各记一次，合格决策只记一票。外部作业结算也可占一次，未结算的预约会预留名额。
- `max_total_tokens` 与 `max_total_usd` 分别限制项目令牌与费用。令牌可能包含估算。零费用执行也会使用次数。
- 达到硬上限后，保留旧账本和运行号。新派工、需计费的补证须先核对授权。只读查看和在独立临时目录运行离线单元测试不会追加该项目的记录。

## 所有否决者的证据要求

在项目中执行 `porg status --next` 查看下一步，执行 `porg status --inbox` 查看人工裁决。计划交接时，Leader 可用下面的请求退回未完成的提案。请替换身份和版本。

```json
{"action":"return","actor":"arch_dev","revision":"REV","reason":"工程负责人同时承担最终验收","suggestions":["给最终验收另派只读评审者，并核对实际派工中的身份。"]}
```

所有声明 `decision_contract.veto_power: true` 的角色、Advisor 和已授权的 Team Leader 都遵循同一条规则。只有角色允许的否决结论才会触发检查。自定义否决词应在团队的 `circuit_breakers.negative_verdicts` 中声明。这个规则不会授予新权限，也不会追溯改写历史票。

1. 写明哪项要求未满足及影响。通常用 `rationale`，部分角色使用 `summary`。
2. 用非空的 `verified_defects` 列出 `requirement`、`counterexample`、`slot` 和 `quote`。引文必须来自本次派工可见的制品版本。盲审按匿名文本核对。决策日志和项目组合信息不能充当证据。
3. 至少提出一项具体修正和验证方法。字段以派工提示为准。软件架构师使用 `action_plan`，代码盲审使用 `required_fixes`，论文评审使用 `required_fixes_for_accept`，买家使用 `concrete_fixes`，没有对应字段时用 `suggestions`。已有的复现、引用和其他校验继续生效。

有些提案只存在于任务正文。显式指定 `requested_slots=[]` 且提示允许时，可以用 `$task` 引用派工时封存的提案正文。角色说明、私人记忆和输出协议不属于正文。普通派工缺失制品时不能借用这个入口。见[跨角色与并行补证测试](../../tests/test_veto_evidence.py)。

下面是[回归测试](../../tests/test_leader_rejections.py)中的虚构例子。该次派工的 `test_report` 包含原文 “late response was accepted”。系统核对引用所在的输入槽、派工时的摘要和逐字引文。其他项目不能直接使用该证据。

```json
{
  "verdict": "REJECT_DESIGN",
  "rationale": "A late response can change an already revoked decision.",
  "verified_defects": [{
    "requirement": "Revoked work stays unaccepted",
    "counterexample": "Revoke, restart and return the old result.",
    "slot": "test_report",
    "quote": "late response was accepted"
  }],
  "dismissed_nitpicks": [],
  "action_plan": ["Quarantine the response and rerun the revoked dispatch case."]
}
```

| 看到的状态 | 怎么做 |
|---|---|
| `REQUEST_DECISION_EVIDENCE` | 把缺项和原任务包交回评审者。保留运行号，预算允许时用 `ingest` 交回修正结果。缺项不会产生决策或增加否决轮次，已发生的调用仍记账。不会自动发起模型重试 |
| `BUDGET_LIMIT` 且仍有待补证运行号 | 已退回的回答用完了额度。先保留运行号和缺项，取得明确的预算授权并核对委托，再提交补证。普通任务和 Sequence 都不会自动重试 |
| 输入摘要改变 | 先核实版本。旧任务不能引用新制品。需要重新审查时按原项目的撤权、对账与派工规则处理 |
| `ASK_HUMAN_HITL` | 查看证据、反例和建议，逐项由有权的人决定。历史回执的 `MISSING` 表示缺项，`UNVERIFIED` 表示未经过这次校验 |
| `CHECKED` | 表示本轮通过所需字段和引用检查。还须由评审者判断引文能否证明缺陷，建议能否解决问题 |

`run --resume` 会保留等待补证的 Sequence 和当前批次。在 `status --coverage` 中，待补证的步骤显示为 `awaiting_evidence`。补证成功后，下一步提示会清除。项目在 `.team/review_returns.jsonl` 单独保留每一次缺项、响应摘要、派工包和费用引用。该日志不含原始回答，不能还原未保存的回答原文。

`porg evolve consolidate --root ./work --json` 收录这些记录。查看 `by_project` 内的 `review_returns`，分别核对退回次数、涉及多少次不同派工、其中多少次后来有了有效决策。同一任务两次补证不会变成两票，重复扫描也不会增加样本数。补证后有决策只说明回执已入账，具体结论和人工状态仍以决策账本为准。

## 复验后的边界

- **外部账单超出预留**。普通 `complete` 仍会拒绝。授权操作员可以在 `reconcile` 中提供原请求的 `key`、`external_receipt`、实际 `spent`、制品摘要 `artifact` 和 `reason`。系统用原请求与结算摘要核对重试，释放预留，记录实际超出金额，并以 `BUDGET_BREACH` 暂停。记录已经发生的费用不会增加授权金额。再次派工前需要重新核对授权及累计预算。外部凭据的真实性由本地操作员负责。
- **经验推广**。制品验收与经验评估使用同一套来源检查。标为 `synthetic`、`dry-run`、`mock` 或 `fixture` 的回执没有独立评估资格。身份和来源由可信宿主声明，标签检查不能认证外部身份。
- **开发轨迹**。双交付工作区为轨迹审查员额外生成运行索引。索引使用匿名的运行摘要连接实际任务包、制品和费用，保留已被后续修复替代的尝试。审查员可以将这些记录和手写的开发历史对照。索引不发送评语、原始提示或私人记忆。
- **额度与复验**。普通路线在硬上限耗尽时，`status --next` 显示 `BUDGET_LIMIT`。保留已发生的开销与审查结果，不能通过重新开项目摆脱累计限制。复验使用独立的审查范围。判断是否合格时还要核对验收标准摘要、制品版本和反例。收到 `BRIEF_READY` 只说明评审报告已返回。
