# Cognitive 本地任务队列

完整安装支持本地 Git 项目。使用 Node.js 22+ 和 Git，先配置提交身份。Skill 目录筛选另需 Python 3 和 PyYAML。普通对话直接使用 [目标与复盘](goal-completion.md)。

## 配置和预览

在项目之外选一个受信任的本地目录存放 queue.json，每个项目使用一个队列目录。队列会执行配置中的程序和验证命令。以下是一个可预览的空队列，替换工作区和测试命令即可使用。

```json
{
  "workspace": "/absolute/git/repo",
  "mode": "supervised",
  "concurrency": 2,
  "timeout_ms": 1800000,
  "default_route": {"platform":"codex"},
  "routes": {"review":{"platform":"opencode","model":"provider/model"}},
  "verify": ["npm","test"],
  "jobs": []
}
```

每个 jobs 条目包含两个 JSON 对象。state 是[调度状态](work-item-scheduling.md)，contract 遵循[派工契约](../adapters/contract.schema.json)。完整可执行样例见 [runtime.test.js](../scripts/runtime.test.js) 的 job 和 fixture 函数。宿主更新队列时原子替换整个文件。

- 任务使用同一个工作项 ID、类型、授权、验收条件和事务幂等键。state.work_item.dependencies 使用带 id 和 state 的对象，合同依赖使用对应 ID 数组。写入时两侧 authorization 都包含 write，state.work_item.ownership 与 contract.task.ownership 一致，writable_paths 列出允许的仓库相对文件或目录。只读任务留空写入路径。
- 新运行使用未过期的 task.run.lease_expires_at。可在 state.reservation 绑定 lease_id、run_id 和 expires_at。state.work_item.lease 代表已有运行。续跑前保存旧 run.checkpoint.ref，准备新的 run.id 并增加 attempt。真实执行按机器时间检查。阶段任务按工作项、阶段、事件版本和尝试次数领取，普通任务按工作项和尝试次数领取，同一事务键的外部写入需先核对已有结果。
- routes 以 task.stage.id 为键，无阶段时使用 phase。可选 model 传给本机 CLI。Codex 只读合同使用 read-only，OpenCode 的工具权限由本机配置控制。Worktree 隔离 Git 工作文件，无法隔离数据库、网络或外部进程。目录范围检查发生在整合前。
- 可选 skills 对象包含 roots 路径数组、available 宿主可用名称 JSON 数组的文件路径和 inputs 已满足条件数组。候选来自当前目录头信息，显式要求保留在 required_skills。支持 metadata.cognitive 下的数组 aliases、requires、excludes、capabilities、triggers、produces。相同名称按目录顺序去重。可单独执行 python3 scripts/skill-catalog.py ~/.agents/skills ~/.codex/skills --query explore-project 。

## 运行与人工审查

在完整 Skill 目录下执行。将 QUEUE 换成队列文件的绝对路径。

| 命令 | 行为 |
| --- | --- |
| node scripts/queue.js preview QUEUE | 预览派工、模型和候选 Skill |
| node scripts/queue.js run QUEUE --execute | 执行一批可调度任务 |
| node scripts/queue.js start QUEUE --execute | 后台轮询，watch 子命令可前台运行 |
| node scripts/queue.js dashboard QUEUE | 在终端持续刷新任务状态，Ctrl+C 退出面板 |
| node scripts/queue.js status QUEUE | 读取运行记录、提交和工作目录 |
| node scripts/queue.js stop QUEUE | 等当前批次结束后停止领取 |
| node scripts/queue.js approve QUEUE --execute ID | 队列停止后，整合已经人工检查的 review 记录。ID 取 status 中的 id |
| node scripts/queue.js recover QUEUE --execute | 异常退出后检查进程，标记待核对任务并释放失效的队列锁 |

manual 仅预览。默认 supervised 留下 review 供人工检查。auto 逐个整合写入成果。每个执行者从已提交的 HEAD 建立独立工作区，范围交叠的写入分批执行。合并候选另建工作区再次验证，通过后快进干净的原目标分支。人工审查要求、共享接口和外部副作用由宿主在派工和允许整合前核对。处理未提交的本地改动后再开始自动整合。

队列目录下的 .ccp-runs 保存 decisions.json、每次尝试的 status.json、events.jsonl、进程输出和测试日志。单次适配器启动使用结果中的 dir。started 只确认操作系统启动进程。检查退出记录和验证证据。失联、超时、合并冲突或部分写入时检查保留的工作区、实际进程和外部效果。恢复命令保留历史，核对完成后由宿主提交新的合法续跑合同。宿主确认整合及证据后再归档工作区。

## 目标和复盘

- workflow.goals 可列出 {"id":"reload","outcome":"刷新后恢复","requires":["api","ui"]}，默认每阶段对应一个目标。state.artifacts 按阶段 ID 提供当前产物版本。产物变化后追加 changed 事件并重新验证。直接改写已绑定的定义需要重新核对计划。最终验收同时绑定 revision 和 fingerprint。
- 失败事件可附 failure_code、method、observation。相同症状即使日志路径不同也会触发重新诊断。用 observation 说明新证据。真实预算来自宿主，收到 stop_run 时由宿主结束旧运行。队列按租约和 timeout_ms 限制执行时长。
- 用 node scripts/reflection.js STATE.json 获取去重后的经验候选。事件可附 lesson，例如 {"kind":"method","summary":"刷新后核对同一记录 ID"}。kind 支持 preference、convention、method、routing、defect。已处理的候选 ID 放入 known_lessons。保存长期经验需要相应授权。

## 多阶段工作项

- 同一 jobs 条目可提供 stage_contracts，键为阶段 ID，值为该阶段完整派工合同。每阶段使用独立运行身份、有效租约和授权范围。模板省略 task.stage 时，队列根据当前阶段填入 id、revision 和 acceptance，显式指定时逐项核对。普通 contract 仍适用于单阶段。事务键继续跨阶段去重。
- 用 verify 指定能实际覆盖阶段验收标准的检查命令。通过验证的只读结果和已整合的写入成果生成 passed 事件。待审核、冲突、失败和未整合结果保留运行记录，核对后再继续。不同分支或缺失的上游提交需要重新核对。工作区、日志与状态文件在 .ccp-runs 中，workflow-*.json 是可交接快照。队列输入由宿主管理，重启按成功记录重建进度。压缩后的证据按原路径追加 .gz 读取。
- run 处理一个批次，watch 和 start 在下一轮选择已授权的下一阶段。needs_contract 表示需要宿主提供该阶段的合同。verify 表示需要核对最终目标。独立审批时重新核对提交、授权和目标分支，原执行租约仅约束执行。排队审核的文件范围和 jobs[].resources 中声明的共享资源名持续占用至整合。拒绝或处理冲突后，确认部分成果已核对，停止队列并使用 node scripts/queue.js release QUEUE --execute ID 显式释放，历史记录保留。
- workflow.requirements 条目使用 id、stage、text、source 和可选 status，取值 active、excluded 或 cancelled。变更通过 changed 事件的 requirement 传入，含 id、text、source、status，沿用事件阶段。撤销或排除后先重排对应阶段。state.decisions 可记录依据、假设和替代决定，status 为 unresolved 且 blocks 包含当前阶段时暂停该阶段。skills.failed 可传入已失败的候选名降低排序。中文意图词与英文标题、描述、阶段和输入条件一同排序。
- node scripts/task-context.js STATE.json 输出目标、约束、验收证据、近期失败和下一步。记录排除项使用 ruled_out。node scripts/skill-metrics.js STATE.json [OTHER.json] 按工作项和事件去重，只有带 evidence 和实际 skills_used 的事件计入各 Skill 参与的结果。失败和需求纠正生成候选回归场景。相同事件中的多个技能共享该阶段结果，不能据此推断因果。
- node scripts/history.js QUEUE 30 只预览各运行占用字节、可压缩日志和可清理工作区。默认保留 30 天，按项目需要指定天数。只有明确授权后才可额外传入 --apply。实际操作需队列空闲，限已整合且提交在当前历史中的干净分离工作区。保留状态记录，跳过待审、失败、未提交或含忽略文件的工作区。

## L1 规则与运行时

- 宿主在队列配置中设置 require_review 为 true，或在 state.work_item.review 设置 required 为 true 和 contributors 数组，声明独立审查要求及其他实现者。队列自动记录任务 actor_id。审查结果由可信宿主写入队列顶层 reviews，键使用 status 输出的记录 id。该记录独立于派工合同。
- 一份通过的审查记录格式为 `{"status":"passed","base":"原始提交","commit":"工作提交","reviewer_id":"独立审查人","read_only":true,"blocking":false,"evidence":"审查报告引用"}`。base 和 commit 使用本次记录的完整 Git 提交号。审查身份和报告真实性由宿主确认。自动模式在后续轮询中核对记录后恢复整合，人工模式还需 approve。整合前会再次核对实时授权。
- 重复失败进入 diagnose 后，提供只读派工合同，将原 writable_paths 追加到 read_only_paths 并清空 writable_paths。task.stage.diagnostic_method 填入不同于上次 method 的具体检查。诊断输出保留在运行日志中，diagnosed 等待宿主核对新证据和提供修复合同。该结果不会生成阶段通过事件。
- 共享阶段有撤销项时，使用结构化 requirements 中仍有效的条目生成当前任务目标和验收条件。请列全该阶段需求。覆盖范围变化时继续核对验证命令与写权限。完全撤销的阶段暂停派工，独立阶段可继续。已绑定旧 revision 的合同需更新，推荐使用省略 stage 的阶段模板。
- Skill 头信息中 requires 指定必须具备的输入，excludes 指定冲突输入。可选目录工具不可用时回退到宿主目录和明确指定的能力。运行中缺少有效预算比例时先请求检查点，已有检查点则等待交接。宿主收到 stop_run 时应结束当前运行，必要时同步保存最后的交接信息。
