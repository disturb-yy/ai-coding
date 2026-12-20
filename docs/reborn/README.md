# Reborn

[技能源码](../../skills/) · [任务统筹](../../skills/reborn/SKILL.md) · [产品探索](../../skills/reborn-sprout/SKILL.md) · [需求分析](../../skills/reborn-think/SKILL.md) · [开发实现](../../skills/reborn-build/SKILL.md) · [问题定位](../../skills/reborn-trace/SKILL.md) · [交付验收](../../skills/reborn-review/SKILL.md) · [知识整理](../../skills/reborn-prune/SKILL.md)

日常直接用 `$reborn` 加任务。只想完成某一环节时单独点名。总入口和分析、开发、排障、评审四个专项入口需显式调用。探索与知识整理保留原有自动匹配方式。

| 想做什么 | 可以直接发送 |
| --- | --- |
| 从想法做到可试用 | `$reborn 给任务列表加一个最近使用的筛选，做一版并验证刷新后的结果。` |
| 边试边探索 | `$reborn-sprout 我觉得找任务有点麻烦，先做一版让我试试。` |
| 只梳理需求 | `$reborn-think 已决定做最近访问，帮我明确排序、去重和验收条件。` |
| 按约定开发 | `$reborn-build 按已确认的规则实现筛选，保留现有默认排序。` |
| 先定位 | `$reborn-trace 重启后筛选条件丢了，只查原因，保留现场。` |
| 只验收 | `$reborn-review 对照需求检查这次改动，重点验证旧记录和空结果，不修改文件。` |
| 知识整理 | `$reborn-prune 整理这个项目已经确认的规则，标出仍有冲突的地方。` |

Reborn Sprout 可继续读取项目原有的 `.discovery` 记录。单独使用时自动衔接知识整理。通过总入口派发时，由调度者单独安排一次收尾。

## 常用入口

- `$reborn 定位并修复导出漏行，独立验收。验收失败时允许再修正一次。`
- `加载 reborn，使用 OpenCode 的无工具调度会话，只读分析这个需求，先不改代码。`
- `$reborn 查一下上次任务卡在哪一步，先核对已写入的结果，不要重复执行。`

总入口通过 route 从一个原始目标创建任务。固定流程直接用模板，OpenCode 和 Claude Code 还可让无工具调度会话只选择流程。写权限由调用者提供，调度子会话无权增加。复杂任务仍可提交自定义依赖图。具体用法见[运行时协议](../../skills/reborn/references/runtime.md)。

## 执行机制

`$reborn` 只负责调度和汇总。即使是单步任务也交给独立执行者。专项技能可单独使用。调度模式下，需求分析、故障定位和验收保持只读，业务修改单独派给开发。执行不可用时报告阻塞。

[运行时协议和命令示例](../../skills/reborn/references/runtime.md) · [派发入口](../../skills/reborn/scripts/runtime.py) · [订单与证据管理](../../skills/reborn/scripts/engine.py)

| 环节 | 责任 |
| --- | --- |
| 调度者 | 理解目标与授权，选择技能、依赖和验收要求，根据回执调整下一批工作 |
| 运行时 | 发现同级技能、校验订单、生成编号和独立验收、串行写入、锁定领取、保存记录、拒绝过期结果 |
| 执行者 | 在单独会话处理订单，回传结论、证据和未完成原因 |
| 宿主 | 提供实际模型、工具和权限隔离，原生派发时负责真实身份和回执来源 |

同一个项目根支持多个只读执行者，写入独占。CLI 适配器为每项任务启动独立会话，共享同一个工作目录。用 isolate 从干净的 Git 根显式创建分离工作树后，可逐个目录提交不同任务并行写入，保留各自成果，不自动合并。用户直接调用专项技能时不经过订单系统。禁止总入口接管业务是技能职责约束，运行时没有撤销当前聊天原有的工具权限。

设计参考 [Noodle 调度技能](https://github.com/poteto/noodle/blob/82d2921c52370f23f29086de81ccfb600939c037/.agents/skills/schedule/SKILL.md)，独立使用无需安装 Noodle。运行需要 Linux 或 WSL、Python 3.11 及以上，以及可用的 Codex、OpenCode、Claude Code CLI 之一或支持独立 Agent 的宿主。

## 调度与交付

| 需要 | 用法 |
| --- | --- |
| 看项目还剩什么 | brief 汇总就绪、执行中、过期和失败的任务，events 按游标获取变化 |
| 明确交付条件 | route --checks 或订单 checks 指定文件、文本、摘要、JSON 值、Python 语法检查，status 重新核对 |
| 继续推进 | loop 按轮派发，遇到失效版本或过期租约停止。状态和事件共同写入检查点 |
| 中途改需求 | revise 按版本增删、替换订单或调整依赖，禁止自动重放已尝试的写入 |
| 扩展流程 | 同级技能在 agents/reborn.json 声明能力和流程，运行时限制写入权限 |
| 汇总多路变更 | integrate 在新工作树组合已验收的补丁，同路径冲突时停止，组合后重新验收 |
| 选择模型和看消耗 | --models 指定各技能的请求模型，metrics 查看用量覆盖、费用、耗时和失败分布 |

运行时只能验证明确写出的条件。未声明条件的开发写入至少须有文件变更，业务效果仍需独立执行者验证。具体命令见[运行时协议](../../skills/reborn/references/runtime.md)。

## 失败时会发生什么

| 情况 | 运行时处理 |
| --- | --- |
| 模型多返回空 evidence_note | 去掉该字段、记录处理动作，仍校验原证据 |
| 写入后回执无法解析且未发现冲突状态 | 有实际开发变更时只读核对，禁止为取回执自动重做写入 |
| 验收指出明确缺陷 | --repair 在满足条件时安排一轮只读定位、增量修复和独立复验 |
| 外部改动、证据不全或身份冲突 | 拦截失效结果，保留历史 |
| 账户或权限错误 | 停止派发，保留原因，避免切换服务商 |

失败处理参考 Noodle 的[失败分类](https://github.com/poteto/noodle/blob/82d2921c52370f23f29086de81ccfb600939c037/internal/failure/taxonomy.go)、[状态核对](https://github.com/poteto/noodle/blob/82d2921c52370f23f29086de81ccfb600939c037/loop/reconcile.go)和[阶段调整](https://github.com/poteto/noodle/blob/82d2921c52370f23f29086de81ccfb600939c037/loop/control_scheduler.go)。Reborn 在 CLI 运行或查询时核对状态，没有常驻后台服务。

## 跨平台使用

| 当前工具 | 示例 |
| --- | --- |
| Codex | `$reborn 先定位问题，再修复并独立验收。` |
| OpenCode | `加载 reborn 技能，用 OpenCode 派发只读需求分析，先不改代码。` |
| Claude Code | `/reborn 使用 Claude Code 派发只读评审，列出遗漏。` |

在当前平台加载技能后，调度者使用同一套订单协议。可明确指定平台和模型。查询本机识别结果可执行 `python3 -B ~/.config/opencode/skills/reborn/scripts/runtime.py backends`。默认选择顺序为 --backend、REBORN_BACKEND、宿主标记、唯一可用的 CLI。多平台有歧义时请指定，不会因鉴权或额度失败自动改用别的平台。

OpenCode 和 Claude Code 的子进程默认仅有文件读取、搜索和按授权编辑能力。需要 Shell 的测试、诊断及探索记录脚本需使用具备此权限的宿主派发或经授权的 Codex 后端。三者使用同一项目根、同一状态目录时可跨平台接续。明确选择另一平台会向其提供目标、必要的技能说明和直接依赖的证据。

## OpenCode 测试文案

在空的临时项目中打开 OpenCode。以下三段依次发送，使用同一目录。已有同名文件时换一个空目录。

**1. 只读分析**

> 加载 reborn，用 OpenCode 派发独立需求分析。我要做一个整数列表求和函数，保留重复值，空列表返回 0。只给出验收样例，不创建或修改项目文件。给出批次 ID、实际执行技能和状态。

预期由 reborn-think 处理，给出重复值、负数和空输入的预期结果，项目目录保持为空。

**2. 开发和独立验收**

> 加载 reborn，用 OpenCode 新建批次 cart-demo。只允许创建 cart.py，实现 total(items)，对整数列表求和，保留重复值，空列表返回 0。为 cart.py 设置 nonempty 和 python_syntax 两项运行时检查。开发后派独立只读复核，静态检查 [2,2,-1] 和 []，报告执行者、检查结果和 complete。不要提交或部署，不要把静态推断写成已运行测试。

预期只有 cart.py 被创建。开发和复核使用不同会话，两项检查通过，推断结果分别为 3 和 0。任何一步缺少证据都应报告缺口。

**3. 接续和防重复**

> 加载 reborn，读取 cart-demo 的状态和事件，只汇总已经写入的文件、复核结论和尝试次数。不要新建批次、重派任务或修改项目。

预期复用原批次和已有证据，尝试次数不增加。若之前未完成，应保留阻塞原因。

可在项目目录独立运行以下命令验证实际行为。只对已检查并信任的示例执行。

```bash
python3 -B -c 'from cart import total; assert total([2, 2, -1]) == 3 and total([]) == 0; print("PASS")'
```

## 回归检查

在仓库根执行以下离线测试。测试使用临时目录，无需模型。

```bash
python3 -B -m unittest discover -s tests/reborn
python3 -B -m unittest discover -s skills/reborn-sprout/scripts
```

可选集成测试 `python3 -B tests/reborn/local_cli.py` 使用真实 OpenCode 和 Claude Code CLI、临时配置和本机回环模拟模型，验证工具范围、文件写入、独立验收及跨平台接续。它不验证线上模型质量或账户可用性。

## 安装布局

从仓库根执行下面的命令，为 OpenCode 链接七个技能。保留仓库目录。已有同名入口时先检查来源，命令会跳过冲突项。启动新会话后用 `opencode debug skill` 检查名称和位置。

```bash
mkdir -p "$HOME/.config/opencode/skills"
for source in "$PWD"/skills/reborn "$PWD"/skills/reborn-*; do
  target="$HOME/.config/opencode/skills/${source##*/}"
  if [ -e "$target" ] || [ -L "$target" ]; then
    printf '保留已有入口 %s\n' "$target"
  else
    ln -s "$source" "$target"
  fi
done
```

Codex 和 Claude Code 可分别在 `~/.codex/skills`、`~/.claude/skills` 下链接同一批目录。使用运行时协议的命令示例时，将 R 设置为已安装的 reborn/scripts/runtime.py 绝对路径。
