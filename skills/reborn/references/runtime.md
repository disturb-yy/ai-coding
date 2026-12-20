# 订单协议

运行在 Linux 或 WSL，使用 Python 3.11+ 标准库。以下 R 为本技能目录下 scripts/runtime.py 的绝对路径，PROJECT 为明确的项目目录。所有命令都用同一项目根和状态位置。只调控制接口，不自行打开业务文件。若项目根未知，先从会话和授权范围确认。

## 从一个目标开始

```bash
R="$HOME/tools/skills/reborn/scripts/runtime.py"
PROJECT="$PWD"
echo '修复导出只包含第一页的问题，保留页面分页' | python3 -B "$R" --root "$PROJECT" route export-fix --workflow fix --write
python3 -B "$R" --root "$PROJECT" run export-fix --write --repair
python3 -B "$R" --root "$PROJECT" status export-fix
python3 -B "$R" --root "$PROJECT" history export-fix
```

route 只创建订单，run 才开始派发。标准输入为目标原文。指定 --workflow 时按固定模板生成，不调用调度模型，适用于所有平台。explore 探索，analyze 分析，diagnose 定位，review 验收，build 开发，fix 先定位再开发，feature 先分析再开发，organize 整理。写入授权由 --write 单独控制。

OpenCode 和 Claude Code 可省略模板，指定 route --backend opencode 或 route --backend claude。调度子会话在临时空目录运行，禁用业务工具，只可从允许列表选出一个流程。运行时校验唯一字段 workflow，使用原始目标编排。不会接受模型提供的命令、路径、改写的目标或新增权限。相同批次和原始请求重复提交复用原结果。明确限制执行平台时 run 也要指定相同 --backend。Codex 使用显式模板或 submit。复杂任务按实际依赖拆分，别将多目标压缩进一个流程。

## 提交和运行

```bash
R="$HOME/tools/skills/reborn/scripts/runtime.py"
PROJECT="$PWD"
python3 -B "$R" backends
python3 -B "$R" --root "$PROJECT" skills
python3 -B "$R" --root "$PROJECT" list
python3 -B "$R" --root "$PROJECT" submit export-01 --write <<'JSON'
[
  {"id":"locate","skill":"reborn-trace","goal":"只读复现导出遗漏，找出首个丢失数据的位置"},
  {"id":"fix","skill":"reborn-build","mode":"workspace-write","needs":["locate"],"goal":"修复导出遗漏，保留分页行为，验证跨页导出"}
]
JSON
python3 -B "$R" --root "$PROJECT" run export-01 --write
python3 -B "$R" --root "$PROJECT" status export-01
```

- 每次提交使用订单数组，最多 100 项。批次与任务 ID 用字母或数字开头，可带下划线和短横线，最长 64 字符。任务省略 id 时按顺序生成 T01 等编号。同批次原样提交可恢复，改变目标用 revise 或换批次。
- 默认 read-only。只有用户授权修改时才同时指定订单 mode 为 workspace-write 并在 submit、run 或 claim 传 --write。只有 build、sprout、prune 可写。开发写入会自动补齐只读复核，已有覆盖全部写入的 review 则复用。要定制验收时将所有写任务 ID 直接列入最终 review 的 needs。将中途评审与其后的改动分批提交。
- needs 中全部通过才可派发。传给下一项的是直接依赖的目标、摘要、证据和文件指纹。任务必须自包含，写清用户限制、成功条件及项目特有要求。不要包含令牌或原始敏感日志。
- run 逐项启动全新执行会话，默认每项 900 秒，可设 --timeout 及 --max-tasks。命令行退出码 0 表示该批次完成，2 表示未完成，1 表示输入或运行错误。重复 run 只领取就绪项。失败后允许的有限恢复见下文。多个进程可并发领取无依赖的只读任务。同一项目根的写任务独占，避免同时使用嵌套项目根或不同状态目录。
- 以 status 的 complete、stale_reviews、results、leases 为准。结果记录线程、命令退出码列表（CLI 事件可用时）、开始结束时间和前后指纹。写订单还单独记录运行时观测到的新增、删除和修改文件，每类保留总数和前 200 条相对路径。清单涵盖该时间段的净变化，不能区分同时发生的外部改动。文件内容变化后旧评审不可交付，针对当前版本另提交复验批次。检查完整目标是否仍有缺口。

## 选择平台

R 使用当前技能目录的实际路径。backends 只列举程序位置及推断值，不测试登录。选择顺序为 run --backend、环境变量 REBORN_BACKEND、宿主环境标记和唯一可用程序。多平台且没有可靠标记时显式传参。指定 --model 只影响本次 run，OpenCode 使用 provider/model，其他平台使用相应 CLI 接受的名称。失败时保持原任务状态，不自动改用其他模型或平台。

| --backend | 启动方式 | 工具范围 |
| --- | --- | --- |
| codex | codex exec | 使用 read-only 或 workspace-write 沙箱，可运行项目命令 |
| opencode | opencode run | 临时专用 Agent 仅开启读取和搜索，写任务另开编辑。不启用 Bash、外部目录和递归派发 |
| claude | claude -p | Read、Glob、Grep，写任务增加 Edit、Write。使用 dontAsk 和严格 MCP 配置，不启用 Bash |

后两者由适配器内联订单技能的正文。工具限制不等同于操作系统隔离。需要运行测试或读写脚本状态时，工具不可用应返回 blocked，保留缺口。宿主自身具备受控执行工具时可走原生派发。只有获得跨平台授权时才把原目标和上游证据带给另一个平台。写任务和验收可分开运行，例如以下两次 run 共用同一订单簿。

```bash
python3 -B "$R" --root "$PROJECT" run export-01 --backend opencode --max-tasks 1
python3 -B "$R" --root "$PROJECT" run export-01 --backend codex --write
```

## 宿主原生派发

宿主支持且允许独立 Agent 时，用 claim 承接一项。不能提供所需权限隔离时用 CLI 或报告阻塞。宿主接口必须返回真实执行者标识。不可把可选技能名当作执行者。

```bash
python3 -B "$R" --root "$PROJECT" claim export-01 --write
```

得到 ready 为 false 时查看 status。否则将 prompt 和 schema 交给新建的独立 Agent，不传回执 token，不继承无关会话。等待后将其原始 JSON 作为以下命令的标准输入，使用领取时返回的 task 和 token 及真实 Agent ID。每次尝试使用新的 Agent。不得模拟回执。

```bash
python3 -B "$R" --root "$PROJECT" report export-01 "$TASK" --token "$TOKEN" --worker "$AGENT_ID"
```

回执只有 status、summary、evidence 三项。status 取 passed、failed 或 blocked。summary 为非空结论，evidence 是字符串列表，通过必须附证据。report 属于受信宿主接口，不是身份认证服务。无法核实结果时不得上报通过。

## 失败恢复

- status 的 attempts、waiting、expired、stale_inputs、stale_reviews 分别记录尝试次数、未满足的依赖、过期租约、已变化的恢复基线和失效验收。history 按任务返回历次执行者、状态、文件差异和原因，不输出领取令牌。待执行项不会把上次的通过结果当成本次结果。
- 仅兼容完整 JSON 代码块、BOM 和已知的空 evidence_note 字段，保留标准化记录。拒绝重复键、歧义状态和缺失的必要证据。宿主 report 格式失败时原租约仍有效，向同一执行者索取更正后的回执，勿重复执行。
- CLI 的只读任务遇到可恢复回执错误或 OpenCode 临时服务错误时最多自动重试一次。鉴权、计费、权限、超时、冲突状态不自动重试。开发写入后遇到可恢复格式错误，若观察到文件变化，仅允许新会话只读核实原目标，后续仍需独立验收。核实前文件再次变化时停止。其他写入故障先检查部分成果。
- run --write --repair 仅处理有证据的明确验收失败。限定一项开发写入、一次原尝试、单一直接依赖的终点验收，其他任务都已通过。仅允许对已知文件的原位改动自动修正，排除新增、删除、检测到的追加、无法确认的基线。程序插入一次只读诊断，传递失败依据和原始约束，再派发增量修复和全新复验。没有诊断证据或再次失败时停止。读写权限依旧由宿主提供，此机制不能阻止越权工具调用或撤销副作用。

失败或阻塞的后续依赖保持等待。继续独立项，必要时另派只读核对。只有在确认旧执行者已停止、已检查部分写入且有新的恢复依据后才执行 retry。活跃任务必须等租约过期，超时缓冲 30 秒。过期不会自动接管，旧回执无法覆盖新尝试。

```bash
python3 -B "$R" --root "$PROJECT" retry export-01 fix --stopped --reason "旧进程已结束，已核对写入范围，缺失依赖已恢复"
python3 -B "$R" --root "$PROJECT" run export-01 --write
```

已执行的写入目标、技能版本或待评版本改变时，提交新批次，带上已确认的事实和剩余目标，避免重复写入。CLI 初始化失败时核对宿主权限，不能通过关闭沙箱恢复。

## 可选工作区隔离

```bash
python3 -B "$R" --root "$PROJECT" isolate "$PROJECT-worker-a"
```

源目录须为干净的 Git 根且没有在执行的任务。目标须为项目外不存在的绝对路径。仅执行 Git 链接工作树创建，从指定提交分离检出，不携带忽略文件和本地环境。每个返回的 root 各自执行 route 或 submit、run、status。不要向多个工作区提交同一份写任务。验收只对各自目录生效，集成后另行复验。共享 Git 元数据，不能当作权限沙箱。保留工作树供用户查看，合并和清理另行授权。

## 存储与边界

状态默认位于 ~/.local/state/reborn 下按项目绝对路径区分的目录。REBORN_STATE 可指向独立、私有且可写的项目外目录，整个项目固定使用同一位置。状态含任务和结论，使用文件锁和原子替换。项目指纹扫描普通文件及符号链接本身，跳过 .git、.venv、node_modules、__pycache__ 目录。外部数据库、服务及排除目录需另外派发验证。只读变化检测不能回滚改动。沙箱权限由宿主落实，技能文件本身无法撤销主会话的工具权限。

## 连续运行与验收

```bash
echo '在 settings.json 中启用导出' | python3 -B "$R" --root "$PROJECT" route prefs --workflow build --write --checks '[{"op":"json_equals","path":"settings.json","keys":["export"],"value":true}]'
python3 -B "$R" --root "$PROJECT" loop prefs --backend opencode --write --cycles 8
python3 -B "$R" --root "$PROJECT" brief
python3 -B "$R" --root "$PROJECT" events prefs --since 0
python3 -B "$R" --root "$PROJECT" metrics
```

route 的 --checks 绑定流程末项。submit 可为单项指定 checks 数组。每条必须含 op 和项目相对文件路径 path。exists、nonempty、absent、python_syntax 无其他参数。contains、equals、sha256 需要字符串 value。json_equals 需要 keys 数组和 JSON 值 value。禁止符号链接、越界和排除目录，文本最多 4 MiB。语法检查只编译。检查上限 64 项，不支持订单传入命令。未指定检查的开发写入至少要有实际变更。文件变化本身不能证明业务正确，仍需独立复核。回执和状态查询都会执行检查，unmet 非空时不能交付。

loop 默认 10 轮，每轮最多派发 1 项。--max-tasks 可改变每轮上限。已有执行者时按 --interval 等待，默认 3 秒。--follow 也可等待外部修订或重试。完成、租约过期、版本失效、不可恢复的派发错误或达到上限会停止。未完成退出码 2，参数或操作错误为 1。每次运行都受轮数限制。--repair 和 run 使用相同的修复额度。

brief 返回全项目的任务状态、就绪项、阻塞原因、租约、版本和最近事件。events 按批次接收上次的 cursor，只返回更新。事件和状态在同一 checkpoint.json 中原子保存。orders.json 兼容旧订单并可从检查点自动恢复。检查点损坏时停止，过期写任务不会自动重发。

## 修订任务

```bash
echo '{"revision":1,"reason":"增加只读复查","add":[{"id":"extra","skill":"reborn-review","needs":["review"],"goal":"复查旧配置兼容性"}]}' | python3 -B "$R" --root "$PROJECT" revise prefs
```

带上当前 revision 和 reason。add、replace 接受带 id 的完整订单，cancel 接受 ID 数组。调整依赖用 replace。运行中、过时版本、循环依赖、取消或重放已尝试的写入都会被拒绝。受影响的待写订单须传 --write。下游重新排队，其他结果保留。自动生成的复核由运行时维护。新增写入前检查用户授权，已执行部分用新 ID 描述增量任务。集成批次固定只读。

## 工作区集成

```bash
python3 -B "$R" --root "$PROJECT" integrate joint "$PROJECT-joint" --write --source "$PROJECT-a" partA --source "$PROJECT-b" partB --goal '逐项核对两项变更和组合后的兼容性'
python3 -B "$R" --root "$PROJECT-joint" loop joint --backend opencode
```

各来源必须属于同仓库、相同 HEAD、无活跃任务，且有覆盖全部写入的有效独立复核。仅收集 Git 可表示并有变更记录的补丁。遇到同路径冲突、归属不明或清单不符时停止。使用临时索引，目标是新建的链接工作树。集成后继承各项检查，可额外传 --checks。仅当目标目录的只读复验通过后才能交付。失败时保留已创建的工作树，不提交、不更新原目录。

## 技能与模型

同级技能可添加 agents/reborn.json。示例见 reborn-build。capabilities、requires、produces 分别描述能力、所需上下文和产物。workflows 把流程名映射至前置技能数组，最后执行声明者。permission 声明不能扩大运行时写入白名单。正文和声明共同决定技能版本。

run 和 loop 可用 --models 指向可信的 JSON 文件，例如 `{"reborn-build":"provider/model-a","reborn-review":"provider/model-b"}`。优先级是 --model、技能名、通配键 *、平台默认。metrics 按平台、请求模型、技能汇总已保存的尝试、通过、失败、耗时和用量。coverage 是各字段有数据的次数。缺少费用时 cost_usd 为 null。各平台缓存口径和计费可能不同，报告为零不代表免费。未建单的调度失败没有计入。通过次数不等同于模型质量测评。
