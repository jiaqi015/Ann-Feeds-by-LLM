# 业主动态 F1 的代码结构

以一次业主决定为主线。编辑端根据环境记录、房源和业主目标生成候选动态。站点只读已经验收的内容，另行保存阅读、偏好、画像和任务。用户发问时，对话服务从当前动态、历史和可用资料构造这一轮回答。

## 小安每天怎样从上一次决定继续

京东每日服务按北京时间 03:00、08:00、13:00 在独立目录运行。DSH 内部模型分别扮演模拟环境、小安、业主和评审。Python 负责限定可见资料、核对引用、决定回退、保存状态。站点问答和已发布的动态库走各自的路径。

```mermaid
flowchart TD
    P[上轮计划和模拟记录] --> Q{有可试的业主动作吗}
    Q -->|有| X[先固定同一对象、条件、时限和目标]
    X --> A[业主采纳建议]
    X --> B[业主暂不行动]
    A --> W[本轮模拟环境]
    Q -->|无| W
    W --> F[核对材料和来源]
    F --> D[沿用上轮策略判断、选题、写稿]
    D --> C{证据和成稿审核}
    C -->|通过| H[F1 展示模拟卡片]
    C -->|未通过| E[停止发布并留档]
    H --> J{公网内容与顺序一致}
    J -->|否| K[保留原稿重试]
    K --> H
    J -->|是| V[复盘行动、环境、判断、选题与成稿]
    C -->|没有新卡| V
    B -.只用于复盘.-> V
    V --> R[模拟阅读实验、追问、反例和下轮策略]
    R --> P
```

| 模块 | 决定什么 | 允许传给下游的内容 |
|---|---|---|
| [行动实验](backend/src/anzhu/feed/consequences.py) | 从上轮本房依据中选一个可逆动作，两次独立会话各自推演 | 主线的对象、动作、经纪人记录、买家反馈与未知项。对照线只留在复盘 |
| [每日编排](backend/src/anzhu/feed/daily.py) | 按模拟时钟接续同一户，无动作时照常观察，行动占用一个事件名额 | 冻结的本轮材料、未决问题。整批完成后写入轮次目录，同一轮重试复用回执 |
| [模拟发布](backend/src/anzhu/feed/delivery.py) | 按审核稿重建展示字段，按轮次只投一次，回读公网 | 站点[只读增量](backend/src/anzhu/shared/daily_feed.py)，原稿和模型记录留在编辑端 |
| [环节复评](backend/src/anzhu/feed/rehearsal.py) | 审核行动对照、环境、判断、选题和反馈，弱项最多再试一次 | 只有目标改善且其他项不降才采纳，跨天只继承已定义的方法 |
| [成稿复评](backend/src/anzhu/feed/rsi.py) | 定向改稿和阅读重排，复查证据 | 修改、暂缓或重排只在副本里对照，已发布原文继续用于分组实验和后续去重 |

**例子**　假设业主昨天可以授权经纪人回访改期买家。先定下目标为弄清改期原因。若回访后买家要求暂停联系，而等待时买家主动解释改期原因，模拟结果为等待更好。第二天的小安只看到暂停联系的记录。备选判断会多检查一次追加动作是否打扰，不能把另一条线的解释写成已知原因。

判定按每条线的目标和反效果分别进行。任一线信息不足就不判胜负。两条线共享前提，模型仍可能引入差异，评审会检查可比性。模拟对照用于找反例，无法估算真实业务增量。查看当批 `run.json` 的 `rsi.action` 可复核实验设计、两条反应与判别结果，`rsi.stages` 保存修改和回退过程。模型权重保持不变。

### 评审和实验如何改进

```mermaid
flowchart LR
    A[行动模拟和原始评语] --> L4[第四层 · 找出没测到的错误]
    L4 --> P[生成正常案例和只错一处的案例]
    P --> B[DSH 新会话盲标]
    B --> C[第三层 · GEPA 搜索追加检查项]
    C --> D[固定留出题比较旧版、候选与全开]
    D -->|没有退步且少错| E[次日行动复核]
    D -->|未通过| F[保留旧版]
    E -->|发现问题时限次重试| A
    F --> A
```

[出题](backend/src/anzhu/feed/probes.py)读取模拟行动、评语和现有题库，DSH 提议新场景。程序固定六类错误，每次只改动一个变量，配一条正常对照。用缺失某项检查的评审逐一验证题库能否识别该遗漏。独立会话看不到答案，成对判对且增加覆盖的场景才追加到下轮题库。满六类后不继续扩充。这是有限的实验设计迭代，无法发明新的错误类别。

[评审优化](backend/src/anzhu/feed/evolution.py)用 GEPA 的自定义适配器把训练集的误判交给 DSH，单轮提议检查项。验证集供 GEPA 选方案，固定的十二道留出题仅在选完后打开。已有正确项必须保留，错误数须减少，正常题不能误报。另列全部启用作对照。留出题多次使用，只是回归测试。模型生成和评阅可能存在共同偏差。

[次日执行](backend/src/anzhu/feed/rehearsal.py)只读取已验证的检查项编号。附加检查发现问题会限制判别得分，触发行动重试，仍不通过则不把该行动写入模拟环境。原有证据、预约和隐私检查始终独立。试验记录在 `run.json` 的 `rsi.evolution`，跨日清单和题库在 `continuity.json` 的 `evolution`。出题内容、对照结果和留出题不能作房源证据。

## 模块化单体

同一仓库交付一个 Python 站点服务和一组离线命令。六个业务模块共用两项契约，即内容协议与标识、时点规则。模块间以普通参数和返回值交互，启动时在 [api/runtime.py](backend/src/anzhu/api/runtime.py) 组装在线依赖。在线站点的发布包不含离线写稿程序。

| 业务模块 | 负责的决定与状态 | 边界 |
|---|---|---|
| [房源与环境](backend/src/anzhu/property/events.py) | 来源、主体、可比条件、预约时间窗、挂牌资料 | 同小区同户型可用于排序，价格可比性仍需证据 |
| [业主](backend/src/anzhu/owner/model.py) | 底线价、画像、偏好和已读 | [选题视角](backend/src/anzhu/owner/lens.py) 过滤敏感内容，底线价在写入前校验 |
| [跟进](backend/src/anzhu/followup/service.py) | 创建、暂停、恢复和周报进展 | 只允许提交 tasks，远端查询在锁外完成，提交时复核任务状态 |
| [编辑生产](backend/src/anzhu/feed/production.py) | 组装事件、选题、生成、审核、成卡和交付核对 | 原始事实与编辑建议分离，未获批准的候选稿不进站点 |
| [推荐分发](backend/src/anzhu/recommendation/ranking.py) | 相关性、打散、形式偏好和跨批记忆 | 读取房源事件。偏好影响选题和排序，不产生房源事实 |
| [小安对话](backend/src/anzhu/chat/engine.py) | 决定取证路径、组装上下文、回答并引用 | 演练卡不读取业主状态。对话只接收读取函数，不能保存任务或修改画像 |

### 事务与隐私

- 线上仍使用共享演练身份和单进程 JSON 存储。[StateStore](backend/src/anzhu/infrastructure/repo.py) 限定各用例能读取或写入的字段。复制草稿、校验、原子替换文件后才更新进程内状态。并行启动多个写进程前需改用跨进程事务。
- 修改偏好时，在同一事务里同步写入推荐信号。写失败时两项一起放弃。完成含有效引用的追问后才记录弱信号，DNT 请求跳过采集。问答失败或用户断开不会触发后续学习。
- [对话生成](backend/src/anzhu/chat/generation.py) 管理开场、流式正文和中断恢复。[查档](backend/src/anzhu/chat/lookup.py) 处理本户资料、DSH 和公开周报。[数字检查](backend/src/anzhu/chat/claims.py) 识别缺少来源的数字。[运行日志](backend/src/anzhu/infrastructure/chat_log.py) 保存问题长度、引用编号和运行指标。
- [依赖测试](backend/tests/test_architecture.py) 检查跨模块导入、并发重试、事务回滚和演练隔离。[发布包测试](backend/tests/test_boundaries.py) 直接在隔离目录加载服务。外部模型、网络和文件访问由适配器提供。

## 领域边界和判断依据

以小区入口计划封闭为例。公告是小区事件。业主在该时段、该入口有预约，才产生带看冲突。业主没有预约时，这条公告可能完全不值得推送。收到公告、选中题目、审核通过和已交付分别记录。

| 业务概念 | 唯一判断位置 | 约束 |
|---|---|---|
| 事件与房源关系 | [EventContext](backend/src/anzhu/feed/context.py) | 同小区同室厅数可以提高排序分，不能自动证明价格可比。预约按入口和时间相交，截止时刻排除在外 |
| 业主有了新进展 | [filter_delivered_events](backend/src/anzhu/feed/history.py) | 同一事实换编号不重发。出现新受影响预约时允许重看公告。历史事实不充当这次证据 |
| 选题单 | [EditorialBrief](backend/src/anzhu/feed/editorial.py) | 明确业主需要、具体取舍、研究问题、事实编号和推断边界。选题不能承诺发布、决定图形或预写答案 |
| 读者能看到的依据 | [inspect_draft](backend/src/anzhu/feed/assessment.py) | 个性化新稿至少一项关键依据要出现在标题、正文或图中。只在内部说明或点开后的回答中引用不算。普通续写要命中改变的事实 |
| 审稿结论 | [decide_review](backend/src/anzhu/feed/assessment.py) | 通过、定向返修、暂缓、退稿。暂缓要求稿件无已知错误且现有材料没有新的决策价值。锁稿和预约冲突不能暂缓 |
| 交付记录 | [commit](backend/src/anzhu/feed/ledger.py) | 对照业主、房源、资料模式、原始批次和实际交付内容。只有匹配的版本才可写进已发历史。线上操作须使用公网上的回读结果 |

这些规则在同一代码库内按职责隔离。环境扩写、动态编辑、站点阅读和对话各自有入口。模型负责提出取舍、写作和语义审核，程序核对主体、时点、引用位置、数字和允许的状态变化。模型可能给出不准确的解释，引用编号匹配本身不能证明语义正确。

站点从 `shared/values.py` 和 `recommendation/taste.py` 复用编号、时点校验和偏好记录，不加载取证、选题或写作模块。卡片的 `meta.prov` 记录审核方式，模型名称留在私有生产回执。旧卡的 `codex+evidence-review` 继续可读。历史模板与补卡脚本已移出工程。

## 改一个行为，先找哪一层

| 想改的行为 | 首先看这里 | 需要保持的约束 |
|---|---|---|
| 环境中会发生什么 | [环境扩写](backend/src/anzhu/feed/environment.py) 和 [环境指令](backend/src/anzhu/feed/prompts/environment.py) | 只给模拟资料追加新事件，核实资料独立输入 |
| 这条变化跟谁有关 | [上下文](backend/src/anzhu/feed/context.py)、[偏好](backend/src/anzhu/recommendation/taste.py)、[选题](backend/src/anzhu/feed/selection.py) | 习惯、待办和范例可以决定写什么，房源结论要有当次事实支持 |
| 标题、摘要、解读、追问写成什么样 | [编辑指令](backend/src/anzhu/feed/prompts/editorial.py)、[输出契约](backend/src/anzhu/feed/contracts.py) | 每段用到的证据单独保留，追问带完整问题和可兑现的首答 |
| 哪条能通过，返修到哪一步 | [本地校验](backend/src/anzhu/feed/validation.py)、[审稿用例](backend/src/anzhu/feed/review.py)、[交付条件](backend/src/anzhu/feed/production.py) | 只修被指出的字段。通过的卡片退出后续返修 |
| 是否需要图，图放在哪里 | [视觉指令](backend/src/anzhu/feed/prompts/visual.py)、[成卡](backend/src/anzhu/feed/cards.py)、[卡片展示](frontend/src/cards.js)、[图表](frontend/src/charts.js) | 图示只能辅助理解。配图按文件摘要校验 |
| 画像和底线价怎样更新 | [业主规则](backend/src/anzhu/owner/model.py)、[写入用例](backend/src/anzhu/owner/service.py)、[仓储](backend/src/anzhu/infrastructure/repo.py) | 先校验再提交。拒绝的值不进入偏好记忆 |
| 对话如何接上上一条 | [对话指令](backend/src/anzhu/chat/prompts.py)、[对话引擎](backend/src/anzhu/chat/engine.py)、[引用和分段](backend/src/anzhu/chat/presentation.py) | 保留卡片编号、历史和引用。首段已发时，下一段从证据和行动接着写 |
| 换模型、接图像能力或查缓存 | [Codex](backend/src/anzhu/feed/model.py)、[站点模型](backend/src/anzhu/feed/runtime.py)、[回执](backend/src/anzhu/feed/checkpoints.py) | 改传输不改业务判断。回放缺失或格式不符时停止 |

## 依赖方向

```mermaid
flowchart LR
  UI[浏览器页面] --> Client[前端 API 客户端]
  Client --> HTTP[HTTP 路由]
  HTTP --> Read[首屏和后续动态]
  HTTP --> Owner[业主写入用例]
  HTTP --> Chat[对话与工具]
  HTTP --> Tasks[跟进任务]
  Tasks --> DB
  Chat --> Gen[两段生成和续写]
  Chat --> Lookup[查档和周报]
  Gen --> RuntimeModel[在线模型适配器]
  Owner --> Rules[业主领域规则]
  Owner --> DB[仓储事务]
  Chat --> DB
  CLI[离线生产命令] --> Environment[环境扩写与复核]
  Environment --> Snapshot[带时点和来源的事件包]
  Snapshot --> Produce[选题与成卡用例]
  CLI --> Produce
  Produce --> Domain[房源证据和预约冲突]
  Produce --> Recommend[个性化排序与分发]
  Recommend --> Domain
  Owner --> Signals[推荐反馈]
  Produce --> Stages[阶段指令和输出契约]
  Environment --> Stages
  Stages --> Port[TextModel]
  Codex[Codex CLI] -.实现.-> Port
  Runtime[站点文本模型] -.实现.-> Port
  Replay[回执回放] -.实现.-> Port
  Produce --> Candidate[审核、混排、生成候选快照]
  Candidate -->|验收后打包| Read
```

代码保留一个 Python 服务和一套可独立构建的前端。按业务职责分目录，在线请求和离线生产各有入口。领域规则可直接接受普通对象跑测试，无需启动 HTTP 服务或模型。依赖方向、发布内容和回放行为由[边界测试](backend/tests/test_boundaries.py)保护。

### 动态生产

1. `feed/environment.py` 接收场景描述并审核新增事实。单独输出环境包，原记录和新增编号一起参与校验。已有事件包可以直接交给生产用例。
2. `feed/production.py` 的 `produce(source, model, ...)` 是代码入口。它收集可用证据，排除重复事件。指定单个业主并启用个性化时，选题先判断眼前要做的决定。多位业主可以共用同一批正文，分别排序。
3. [阶段目录](backend/src/anzhu/feed/prompts/__init__.py)将用途、指令和输出结构绑定。续写选题、锁定正文、定向返修各自组装实际指令。调用者再加入本次资料。检查命令仅读取模板和契约。
4. `review.py` 分开生成正文和追问，合并程序校验、依据使用情况与模型意见。最多两轮修订，`revisions.py` 限定改动字段。复用正文须匹配输入摘要、原稿和审核记录。
5. `cards.py` 组装可展示的 Post，`ranking.py` 按业主排序。严格整批条件由 `editorial.check_candidate_batch` 负责。编排命令用 `bundle.py` 输出独立目录，`mix.py` 对照原记录重建候选。读回发布结果后再由 `ledger.py` 确认交付。生产、混排和发布分别执行。
6. `taste.py` 决定偏好效力，`memory.py` 负责私有文件的加锁与原子更新。站点仍是共享演练身份。个人生产记忆按资料模式、房源和业主隔离。模拟事件不进入 DSH 事实检索包。

### 前端与服务

- [页面模板](frontend/index.template.html)包含空的首屏数据槽。[构建器](frontend/build_frontend.py)生成带内容摘要的模块映射和资源链接。`frontend/app.js` 组装页面，`src/feed.js` 管理筛选与后续加载，`src/chat.js` 管理会话，`src/owner.js` 处理任务和我家，`src/composer.js` 处理输入。
- [首屏数据](backend/src/anzhu/api/bootstrap.py)合并只读内容和当前状态。服务端把前 10 张写入 HTML，其余按版本获取。分开托管时，空数据槽会触发 `GET api/bootstrap`，静态站点需把同路径下的 `api/` 代理给后端。所有网络请求集中在 [api.js](frontend/src/api.js)。
- `api/legacy_cards.json` 保存存量卡片的标题、配图、问题和分类修订。构建时由 `shared/schema.py` 的 `published_content` 去掉旧解读、预设回答和旧对比表。完整问题来自 `q`，卡片名来自 `chat.name`，共享入口只保留问句。离线审核稿保留回答样例，交付登记先复核原稿，再核对发布字段。
- 追问传 `text`、`post_id`、`history`。成稿中的参考答案仅用于离线审核。线上以当前问题和证据生成判断，再流式解释，演练卡只接续同卡历史。只有最终回答事件代表完成。断流或模型不可用时显示重试，切换提问时取消旧请求。
- `deploy/build_release.py` 明确列出服务模块、网页资产、内容快照和资料文件。初始任务、画像和偏好来自选定快照，线上已有状态由启动脚本保留。编辑命令、模型回执、测试和开发机聊天日志不进入服务包。

## 验证与维护

[操作命令](README.md)包含离线自检、启动和打包。[生产方法与验收](docs/业主动态持续生产.md)说明跨业主对照、交付回读和仍未解决的案例。[早期架构沿革](docs/架构沿革-v1-v10.md)保留设计取舍和历史验收记录。

### 分组实验与每日复盘

[模拟业主阅读](backend/src/anzhu/feed/traffic.py)只读取合格卡片的标题、摘要、解读和追问。盲评结果只影响后续模拟的预览段落顺序及编辑提示。事实、交付登记和线上偏好保持独立。[站点实验](backend/src/anzhu/api/traffic.py)仅接受显式启用的卡片，服务端分流，浏览器自愿参与，按实验隔离 SQLite 记录。[共用统计](backend/src/anzhu/shared/traffic.py)复用指标和比较条件，校准只接受文案一致、来源不同的两份汇总。
