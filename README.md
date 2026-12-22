# Ann Feeds by LLM

帮助卖房业主从每天的房源、带看和片区变化中，判断哪些事值得跟进。小安根据当前动态和对话上下文先给简短判断，再流式补充依据或下一步。点击引用可以查看原始记录。

[体验 F1](https://keopenday.com/f1/) · [密钥与运行数据](SECURITY.md)

| 模块 | 作用 |
| --- | --- |
| 动态生产 | 从有来源的事件里选题、写稿和复核，保留证据与演练标记 |
| 个性化 | 结合业主目标、偏好、预约和近期动态安排优先级 |
| 小安问答 | 结合卡片证据多轮追问，区分他人案例与自家情况 |
| 服务与前端 | Python 提供 API，原生 JavaScript 展示动态、任务和房源资料 |

仓库附开发样例。数据会与线上已审版本有所不同，真实业主状态和生产凭据单独保管。

[代码结构和职责](ARCHITECTURE.md) · [动态生产与验收](docs/业主动态持续生产.md) · [生产指令目录](backend/src/anzhu/feed/prompts/) · [前端入口](frontend/app.js)

## 业务模块

[架构与依赖图](ARCHITECTURE.md) 说明六个业务模块各自负责的规则、读写范围与测试。离线编辑沿用 `python3 -m anzhu.feed`，站点沿用 `python3 -m anzhu.api.server`。已有内容与状态文件可直接使用。

旧的 `POST api/turn` 和 `POST api/turn/:id/answer` 已移除。接入方请从同一次 `POST api/conversation/stream` 请求接收开场、正文和最终回答。非流式客户端可继续使用 `POST api/conversation`。直接导入 Python 内部模块的脚本需按新目录调整，组装小安可参考 [api/runtime.py](backend/src/anzhu/api/runtime.py)。

## 从项目根目录开始

使用 Python 3.12 和 Node.js 24。基础服务使用 Python 标准库，离线测试无需模型密钥。

```bash
git config --local core.hooksPath .githooks
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements-dev.txt
export PYTHONPATH=backend/src
python3 frontend/build_frontend.py
bash run-tests.sh
```

前端以 `frontend/index.template.html`、`app.css`、`app.js` 和 `src/*.js` 为源码。修改后重新生成 `index.html`。构建用 Python 标准库。默认跑后端 pytest 和前端 Node 内置测试，已在 Node 24 上验证。只跑后端时用 `bash run-tests.sh -q`。

## 查看模型具体收到的指令

```bash
python3 -m anzhu.feed.prompts
python3 -m anzhu.feed.prompts select
python3 -m anzhu.feed.prompts write
python3 -m anzhu.feed.prompts viewing-notice
python3 -m anzhu.feed.prompts followups --schema
python3 -m anzhu.feed.prompts repair --fields q2 visual
python3 -m anzhu.feed.prompts repair --fields q2 visual --schema
python3 -m anzhu.feed.prompts second-part
```

目录直接读取运行时使用的指令。动态资料和历史消息在请求时注入。查看指令无需模型或业主数据。返修预览用 `event_id` 作占位，实际生产逐事件限定可改字段。

## 单独扩写环境，再给指定业主生成动态

两次调用可以分开运行。第一步只增加带来源的模拟事件。第二步使用保存的文件，也可以直接从核实过的事件包开始。命令在本项目根目录执行，使用已登录的 Codex CLI。

```bash
export PYTHONPATH=backend/src
out=$(mktemp -d)
python3 -m anzhu.feed.environment --input backend/examples/feed_agent/dec12.json \
  --brief "延续现状，构思同小区两居、带看反馈和客餐厅首图的变化" \
  --count 3 --work "$out/history" --out "$out/environment.json"
python3 -m anzhu.feed --input "$out/environment.json" --new-only --owner showings \
  --photo-library backend/data/content.json --work "$out/writer" --out "$out/cards"
```

只验证客厅首图这一个案例时，使用仓库里的[已审环境样本](backend/examples/feed_agent/owner-environment-v1.json)。

```bash
python3 -m anzhu.feed --input backend/examples/feed_agent/owner-environment-v1.json \
  --new-only --event framing --owner showings --photo-library backend/data/content.json \
  --work "$out/one-work" --out "$out/one"
```

- 环境由主体、时点、来源、事实、待核实项和可比条件组成。扩写只接受 simulated。每次保存新增编号和资料校验值。可以修改 owners 重新取舍角度。原始事实改变后要重新审核。核实事件按原有 verified 格式传入，省略 --new-only。
- 单业主选题时，每批只传一次目标、待办、记忆、关注和近期标题。逐事件补充本栏目偏好、近期同题标记、预约冲突和本次新增事实。直接影响已约带看的事件必须选，其他变化没有新的卖房取舍就跳过。
- 成稿围绕选题单和本事件证据。目标、待办、记忆帮助判断先讲什么，形式偏好只在同样能说清时择优。追问和复审看实际卡面及图表，不接收未采用的布局建议。多业主共用正文时只按业主分别排序。
- 一张卡给出标题、摘要、解读、按需选用的 HTML 图表或已审插图、可兑现的追问。每段有自己的依据。点击传完整问句和卡片编号。新问题继续走聊天服务。
- 单业主普通批次全部搁置或重复时，命令成功结束且不创建输出目录，后续流程应保留上一版。指定 `--event`、`--new-only` 或 `--simulate-count` 时仍须满足指定交付要求。
- 查看 index.html，run.json 留有完整生产记录。--new-only 要求新增卡全部通过。模型超时后重用同一个 --work 和未创建的 --out，可从已完成的步骤接续。需要重试未通过的编辑意见时用新的工作目录。
- 混排和发布是独立步骤。先使用下方的 anzhu.feed.mix --run 检查回放结果。发布包独立组装。网页读取展示数据，生产过程中的原始记忆、写作指令和模型回执留在编辑端。服务端读取已审快照，打开网页不会重新调用写作模型。

## 本地运行

浏览动态无需密钥。启用真实问答时，从本机安全配置向进程注入变量，名称见 [.env.example](.env.example)。应用不会自动加载该文件。部署脚本仅供配置好服务端权限的环境使用。

```bash
PYTHONPATH=backend/src python3 -m anzhu.api.server --host 127.0.0.1 --port 18941 --static frontend --data backend/data
# http://127.0.0.1:18941/
```

## 新动态的生产、排序和混排

### 每日演练与 RSI

每日任务只用单业主模拟材料。每个模型步骤单独启动一次 DSH headless，通过标准输入提供资料，在空目录中以只读权限执行。各步骤需要同会话的完成回执与用量，出现工具调用、模型不可用或缺少回执时中止，上一批仍可用。服务器为任务单独安装只引用环境变量的 anzhu 配置，位置为 `/etc/f1-daily/profiles/anzhu`。服务从环境文件读取模型凭据，临时会话随调用清理。运行 `PYTHONPATH=backend/src python3 -m anzhu.feed.daily --root "$HOME/.f1-daily" --seed backend/examples/feed_agent/daily.json --scheduled`。同一轮重复调用返回已有回执。省略 `--scheduled` 保留手动按天演练的方式，当天已有分时结果时返回最近一轮。

**京东 F1 先展示，后复盘。** 定时服务另带 `--publish-dir /var/lib/f1-daily/public`。生成时使用上一轮的策略。独立来源核对、选题、成稿和证据审核通过后，把带“模拟”标识的卡片按本轮排序放在推荐流前面。公网回读与原稿的展示字段和顺序一致后，才运行本轮 RSI。没有新卡时只复盘。上面的本地命令只做私有演练。

1. 每轮默认模拟三件事。有可试的业主动作时，[行动实验](ARCHITECTURE.md#小安每天怎样从上一次决定继续)先固定上轮建议、观察对象、时间和成败条件。分别模拟采纳和等待，预先指定采纳线占一个事件名额。对照线只进入复盘。对照结论仅选择一条固定提示，供小安尝试另一种判断。按上轮待解问题和可能反例设计场景，核对连续性、可信度和区分度。冻结事件、来源及业主状态。复盘时可从同一起点重新出题一次。
2. 用同一组材料独立尝试两种卖房判断，核对依据、小安可做的准备、业主可做的选择和继续等什么。复核所有选题，包含暂缓事项。每一环节至多生成一份对照方案，目标提高且其他项不退步才采用。若原判断的行动项不合格且整版退步，可单独取回对照方案中改善的那一项，锁定其他字段后再复评一次。判断以外的环节各项达到 4 分即停止。评分为 1 到 5，发布后复评仍低于 3 时不沿用该方法，反馈低于 3 时舍弃假设。
3. 标题、正文、图表和追问经证据审核与限次返修。按内容 v6 九项权重和顺序阅读 v2 复核。证据一致性必须 5 分，内容至少 2.50，决策、追问、推动决策和整批阅读各至少 3 分。弱项可另试一次定向编辑，重新审稿、评分。多卡可对照另一种顺序，保护预约，不以删卡提高均值。线上复盘在副本上试改、暂缓和重排，预约冲突单列。已发布版本不随试验改写。
4. 模拟业主追问，提出检验条件和反例。零卡也保留判断和复盘。下轮将模拟问题与已采纳的方法带回相应步骤，把卡片薄弱项带入选题、写作、追问和审稿。只使用预定义方法，反馈不能成为事实、业主偏好或已送达记录。

5. 有行动对照时，DSH 另行提出实验题，GEPA 搜索附加检查清单。通过独立案例后才用于下一轮。环境为 Python 3.12，使用 `python3 -m pip install --require-hashes -r deploy/requirements-rsi.txt` 安装到每日服务的专用环境。模型仍走 DSH。详见[评审和实验如何改进](ARCHITECTURE.md#评审和实验如何改进)。本步骤参考 [Bloom](https://github.com/safety-research/bloom) 的场景生成和独立评审流程，使用 [GEPA](https://github.com/gepa-ai/gepa) 的优化接口。

每轮目录内的 index.html 展示候选、评分和策略取舍。run.json 保留试验原稿、复评、采用或回退原因，以及模型回执。continuity.json 保存等待条件、模拟假设、策略、最近 16 条素材、8 张候选和 90 个去重指纹。模型自评仅供模拟对照。

独立的 `f1-daily.timer` 每天按北京时间 03:00、08:00、13:00 调用 `f1-daily.service`。目录按轮次命名，如 `2026-12-22T03`。每轮接续上一份完整结果，包括升级前的日期目录。停机后只补最近已到的一轮，失败后十分钟重试。运行目录独立于网站，输出放在私有的 /var/lib/f1-daily/batches。用 `systemctl list-timers f1-daily.timer` 查看排程，用 `journalctl -u f1-daily.service` 查看结果。需要暂停时执行 `systemctl disable --now f1-daily.timer`。部署使用同一提交的独立编辑包。站点从发布快照和只读增量组装动态。每次发布代码都核验基础快照和叠加后的公网列表。

京东部署时将 `deploy/f1-site-daily.conf` 作为 `f1-site.service` 的 drop-in，挂载编辑端独立的 `public` 目录到 `/run/f1-daily-public`。增量目录由每日服务持有，权限 0755，外层状态目录仍为 0700。只有明确带 `production.daily` 绑定的华清嘉园示例库会接收对应单户模拟批次。单轮文件以独占方式写入，读回后在私有的 `.work-轮次/delivery.json` 保存交付回执和连续状态。复盘若中断，下一轮仍能接上已展示的卡片。移出单轮文件会在下次读取时撤下该增量，原发布快照保持不变。

Agent 读取事件、资料和业主状态，核对主体与时间，用 Codex 写作并单独复审，随后按业主状态生成排序。输出兼容现有 F1 的 Post 协议，并提供可直接打开的双状态对比。运行需要已登录的本地 Codex CLI。

```bash
PYTHONPATH=backend/src python3 -m anzhu.feed \
  --input backend/examples/feed_agent/qiyun.json \
  --out /tmp/f1-feed-agent-01
```

传入一个新的输出目录。中断后可以用相同输入与相同的 `--work /tmp/f1-feed-work` 接续已完成的模型阶段。`index.html` 显示两种业主状态。`run.json` 保留资料、成稿、排序原因与模型运行记录，每种业主状态有独立的 `content.json`。

`mode=verified` 接收已登记的来源资料。`mode=simulated` 用于演练，配合 `--simulate '描述要模拟的变化'` 可先产生虚构原始事件。`--simulate-count 10` 要求十条新事件全部成卡后再出包。

这次华清嘉园的两种业主状态和同一批十条事件保存在 [完整输入](backend/examples/feed_agent/f1-mix-records.json)。将上例的输入换为此文件即可从原始资料重新生产。从空事件开始演练可以用 [上游输入](backend/examples/feed_agent/f1-mix.json)，再传入 `--simulate` 和 `--simulate-count 10`。若只需重新编辑追问和数值图，可在同一份完整输入上追加 `--reuse-articles /path/to/accepted/run.json`。程序核对来源批次、修订和正文，通过后固定标题、摘要、解读和我家关联，重新调用编辑与复审模型。

把选定业主状态的新卡混入当前动态库，输出到隔离目录。每两条存量卡间放一条新卡，两路各自保序。

```bash
PYTHONPATH=backend/src python3 -m anzhu.feed.mix \
  --base backend/data/content.json \
  --run /tmp/f1-feed-agent-01/run.json --owner showings \
  --out /tmp/f1-feed-candidate/content.json

PYTHONPATH=backend/src python3 -m anzhu.api.server \
  --host 127.0.0.1 --port 18942 --static frontend --data /tmp/f1-feed-candidate
```

发布包读取已经验收的动态库。默认使用项目中的 `backend/data/content.json`，也可用 `python3 deploy/build_release.py --content /tmp/f1-feed-candidate/content.json --output /tmp/f1-package` 打包指定候选。构建时仅将展示字段、问句和证据提供给站点。设计与证据口径见 [动态 Agent 架构](ARCHITECTURE.md)。

读同一批动态时，改用 `--owner prelisting` 即可重排。可传入带时区的 `--as-of` 或最新的 `--owner-state`，输出到另一个候选目录。只需追加其他批次的已排好快照时，仍可以用 `--bundle`。

本次十张已审定的 F1 卡及两套排序已归档到 [审定批次](backend/examples/feed_agent/f1-mix-accepted.json)。在混排命令中传入 `--run backend/examples/feed_agent/f1-mix-accepted.json` 即可重放本次结果。

需要教学配图时，从混排后的内容中选一张已审核的新卡。生产机使用已登录并支持内置生图的 Codex CLI，以及 Python 的 Pillow 包。示例中的 ID 是本地虚构的首图卡。

```bash
PYTHONPATH=backend/src python3 -m anzhu.feed.illustrate \
  --base backend/data/content.json --post feed-b96427e620374d2a \
  --assets frontend/assets/feed-photos --work /tmp/f1-cover-work \
  --out /tmp/f1-cover-candidate
```

输出目录内的 `content.json` 可直接交给 F1 的 `--data` 入口，`illustration.json` 记录选图理由、提示词和每轮看图意见。选图、跳过或退回的结果均有记录。[生产和复核说明](docs/业主动态持续生产.md)

## 打包和发布

```bash
# 仅打包。独立目录便于比对，保留已有 release。
candidate=$(mktemp -d)
python3 deploy/build_release.py --content backend/data/content.json --output "$candidate/site"
```

显式指定已验收的内容快照。默认开发库与已发布快照可能不同。省略 `--output` 时会替换本项目的 `release/`。浏览候选时将 `--static` 和 `--data` 分别指向包内的 `frontend` 和一份临时的 `backend/data` 副本。

### 京东与 GitHub 双发布

在 main 提交审核过的改动后，执行 `bash deploy-to-f1.sh`。可先执行 `bash deploy-to-f1.sh --check` 只检查和构建。需要本机 GitHub 授权及京东 SSH 访问权限。

1. 校验 Git 远端、提交关系和工作区，扫描敏感文件，从提交快照运行测试。默认在临时目录读取京东当前动态，只有显式传入已验收的 `content.json` 才更新内容。
2. 在京东发布锁内复核原动态库摘要，切换服务后核对版本、页面、模型状态与公网全部动态。每个版本根目录的 `build.json` 记录提交号、动态库和卡片列表的 SHA-256。
3. 向 GitHub 仓库原子推送 main 和 `jd-rel-XXXXXXXX` 标签，回读验证两者均指向该提交。GitHub Actions 执行离线测试，不持有生产密钥。

上传前把预定版本、原版本和构建摘要写入本地 Git 目录的 ann-publish.json。京东已切换但回执丢失或 GitHub 推送失败时，执行 `bash deploy-to-f1.sh --resume`。它会核实线上版本及内容，只补发 GitHub。若京东仍为原版本，执行 `bash deploy-to-f1.sh --abort`。它在京东发布锁内核对原版本，标记该次切换已取消，随后在本地 Git 目录归档回执。锁被占用、版本变化或连接失败时保留回执。取消后用原来的参数重新发布，生成新版本号，保留旧目录用于排查。回退代码通过 main 上的恢复提交和同一发布流程完成。

运行 `anzhu.feed.ledger` 登记实际交付时始终核对公网动态，旧的 `--verify-live` 参数可省略。离线演练工具单独以临时文件验证快照。独立环境扩写命令也支持 `--provider runtime`，使用服务配置的模型。

## 在线接口

总结和单卡追问统一走受来源校验的流式 POST。旧的 GET `api/summary` 和 `api/posts/:id/conversation` 已移除。画像和底线价的确认日期按北京时间展示，保留原始时间戳。

共享演练空间最多保存 200 条任务，包含预置和已结束的记录。满额返回 409，仍允许查询、修改和按相同 ID 重试。可选的 `due` 使用 YYYY-MM-DD，有效动作见 `backend/src/anzhu/followup/tasks.py`，最多提交 6 个，每个标签最多 40 个字符。非法参数返回 400。

| 方法 | 相对于 /f1/ 的路径 | 用途 |
|---|---|---|
| GET | `api/bootstrap`、`api/feed-tail?v=版本` | 完整初始化或按版本补齐首屏之后的动态 |
| GET | `api/posts`、`api/posts/:id` | 浏览原始动态或单卡 |
| POST | `api/conversation/stream` | 传当前动态和历史，接收逐行 JSON 及最终回答 |
| GET、POST | `api/tasks`、`api/prefs` | 查询和保存跟进任务、偏好与底线价 |
| PATCH | `api/tasks/:id`、`api/profile/:idx` | 任务仅接受 `status`（进行中、已暂停、已结束），画像支持修正或确认 |
| POST | `api/reads` | 合并已读记录 |
| GET | `api/health`、`api/dsh/status` | 服务状态与工具状态 |

`infrastructure/harness.py` 读取服务环境中的 `ANZU_LLM_API_KEY`、`ANZU_LLM_BASE_URL` 和 `ANZU_LLM_MODEL`。默认对话中，明确核对本户档案的已知字段时，模型直接使用与发布包同步的事实快照，标记为 `meta.engine=owner_record`。指定 DSH 或要求查资料时由 `infrastructure/dsh_bridge.py` 检索，只有收到工具完成回执才标记为 `source=dsh`。卡片按钮只传入问题和卡片编号。回答由模型结合当前证据与上下文生成，生成失败时界面提供重试。访问页面或回放旧结果均不能证明当前模型和外部工具可用。

## 历史内容

日常生产从 `anzhu.feed` 进入，发布只读取选定的内容快照。早期模板、导入和补卡脚本已移出工程。

### 业主阅读实验

每轮整批通过原有审稿后，取排序第一张有摘要、解读和追问的合格卡。没有合格卡就跳过。两版只交换进展与建议的顺序。DSH 分八个会话，每次只看一种顺序，按十二个虚拟业主各自的关注点、时间、经验和原计划做选择。每组 48 人，画像逐对平衡。详见 `run.json` 的 `rsi.traffic` 和模拟批次预览。部分调用失败时放弃该次比较。

每个虚拟业主只给一个主要反应。阅读含所有未略过的人，点开含继续追问，采纳含改变决定。模拟的决策变化人数除以全部分配人数是主指标。每组至少 48，分组人数差不超过总人数平方根的三倍，两组 Wilson 区间分离，且误解不增加、采纳不下降才记一次胜出。连续两张不同卡都胜出，才在下一批模拟预览切换顺序。批量角色来自同一个模型，区间只用作筛选，无法提供真实用户的独立样本或因果证明。

站点实验默认关闭。设置 `ANZU_TRAFFIC_POST` 为指定已发布且可分段的非模拟动态编号，`ANZU_TRAFFIC_PERCENT` 为 1 到 100 的整数百分比，重启生效。清空任一项并重启即可停止。启用后，在指定卡上自愿参加的浏览器按实验编号和本地随机编号固定抽样，入组各半。浏览器开启 DNT 或 GPC 时不参加。按实验与浏览器去重，卡片可见达到 35% 记曝光，持续 3 秒或明确投票记阅读，点击卡片问题和发起后续提问分开计。采纳或改变计划由用户自己选择，修改覆盖前值。实验库只存分组、摘要编号、时间、行为标记及反馈选项，退出删除该条记录。按入组时间统计近 30 天，下次入组时清理过期记录。

只在服务端运行 `python3 -m anzhu.api.traffic 数据目录 实验编号` 查看汇总。可在离线环境追加 `--panel 同版模拟批次/run.json` 复核差距。正文、标题、追问版本须一致，且每组至少 48 个入组浏览器、10 份明确反馈。自报改变计划与实际行动有差距，校准结果只供复盘。站点只读取审核通过的展示字段。实验结果仅供下轮改进，不触发改稿发布。
