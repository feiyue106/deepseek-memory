# deepseek-memory

一个给长期陪伴型 AI / 个人助理用的本地记忆库（v1.3）。

它不是向量数据库重造轮子，而是把「一个人说过的话、约定、喜好、进展」整理成可查询、可维护的小型 SQLite 记忆层：

- **原话照记不改**：聊天记录、记忆卡、手工录入的原话按时间入库。
- **备注挂最新原话**：同一主题只有一条「备注」，分三格——现在到哪 / 下一步 / 别动；新原话来了只更新「现在到哪」。
- **同一件事取最新**：命中主题时先给备注三格，旧原话沉底。
- **入库门禁**：新原话必须带 `topic` 和备注（备注可先写「待补」），检索时没备注的条目标 `[缺备注]`。
- **规则打分入库（可配置）**：权重和分数线放在 `score_config.json`，用户自己可改；默认面向轻度聊天陪伴：喜好 / 约定 / 关系 / 重要日子 / 日常（吃饭、心情、身体）都 ≥ 干活类，带「项目 / 进度 / 任务」不会自动高分。
- **手动加减分**：入库时 `--bonus`，入库后 `adjust.py entry`（单条）/ `adjust.py category`（某类权重），每次调整都写日志可查。
- **待定保质期 + 回收表**：待定条目会过期，过期标「已丢弃」并挪进回收表，放两周后再标「已清」，全程不真删。
- **虚词过滤**：检索时先滤掉「为什么 / 怎么 / 是不是 / 那种感觉」等虚词；只剩虚词时用上一条查过的实词兜底。
- **可选的本地向量联想**：关键词结果后面追加语义相近的条目；嵌入服务不在就安静跳过。
- **功能分区**：存记忆（入库 / 备注 / 待定 / 加减分）和调动记忆（检索 / 联想 / 备注查看）分成两块，靠命令和文件来回传。
- **脱敏导出**：`sanitize.py` 把库导出成脱敏 JSONL，方便分享示例或做公开数据集。

## 目录

```
deepseek-memory/
├── build.py          # 从数据源重建 mem.sqlite（保留 notes / 手工入库 / 向量表 / pending / recycle / score_adjust）
├── score.py          # 入库规则打分（纯本地，读 score_config.json）
├── score_config.json # 打分权重、分数线、extra_words（用户可改）
├── add_entry.py      # 受控入库入口（必须带 topic + note；打分：入库 / 待定 / 不入库；--bonus）
├── adjust.py         # 手动加减分 / 改权重 / 查调整日志
├── notes.py          # 备注三格维护：list / show / set / del
├── pending.py        # 待定区 + 回收表维护：list / show / admit / drop / sweep / recycle
├── search.py         # 关键词检索 + 备注置顶 + 旧原话沉底 + 虚词过滤 + 可选向量联想
├── embed.py          # 给 entries 算 embedding 存进 vec 表（OpenAI 兼容接口）
├── sanitize.py       # 导出脱敏 JSONL
├── requirements.txt
└── data/
    └── seed.jsonl    # 示例种子数据
```

## 快速开始

只需要 Python 3.9+（标准库 + sqlite3）。

```bash
# 1. 用 data/ 里的种子建库
python build.py

# 2. 搜一下
python search.py 白米饭

# 3. 补一条备注（三格）
python notes.py set 示例·喜好 now="喜欢白米饭" next="下次请吃饭先问米饭" dont="别把菜盖在饭上"

# 4. 新增一条原话（必须带 --topic 和 --note，--note 可先写 待补）
python add_entry.py --topic 示例·观影 --note 待补 --text "周五晚上一起看电影" --date 2026-01-05

# 5. 只看打分（不打入库）
python score.py "周五晚上一起看电影"

# 6. 手动加分/扣分（入库时 / 入库后）
python add_entry.py --topic 示例·日常 --note "出门散步" --text "周末去公园" --bonus +2 --why "想记"
python adjust.py entry 3 +1 --why "这条重要"
python adjust.py category work set:3 --why "我也想记干活进度"
python adjust.py log --tail 10

# 7. 看待定 / 转正 / 丢弃 / 每晚扫一眼（到期进回收表）
python pending.py list
python pending.py admit <id>
python pending.py drop <id>
python pending.py sweep
```

## 功能分区：存记忆 / 调动记忆（v1.3）

| 分区 | 管什么 | 入口（命令） | 产出 / 回传 |
| --- | --- | --- | --- |
| **存记忆** | 原话入库、打分路由、待定回收、备注维护、手动修正 | `add_entry.py`（门禁 + 打分 + `--bonus`）、`pending.py`、`notes.py`、`adjust.py category/entry` | 写 `entries` / `notes` / `pending` / `recycle` / `score_adjust`，以及 `manual_entries.jsonl`、`adjust_log.jsonl`；`build.py` 重建时全部保住 |
| **调动记忆** | 按需检索、联想、看备注 | `search.py 关键词`、`notes.py show`、`score.py "原话"`（只预览打分）、`adjust.py list/log` | 只读：备注三格置顶 → 关键词命中 → `[联想]` 段；`search.py` 不写记忆内容（只写 `.last_search.json` 记上一条实词） |
| **来回传** | 存 → 调：入库后 search 立刻能查到；调 → 存：查的时候发现缺备注/记错了，用 `notes.py set`、`add_entry.py`、`adjust.py` 回写 | 退出码：0 成功；2 门禁拒绝（缺 topic / note） | `.last_search.json` 供虚词兜底 |

一句话：**存记忆只走 `add_entry.py`（+ notes / pending / adjust），调动只走 `search.py`，两边不混着改。**

## 数据源

`build.py` 默认读 `./data`，可用 `--src` 指定其他目录、`--out` 指定数据库路径。目录下三样都可有可无：

### 1) `chatlog/*.jsonl`

每行一条聊天消息：

```json
{"chatId": "private:10001", "who": "小明", "t": 1767196800000, "text": "晚上好"}
```

`build.py` 会按时间切成不超过 30 分钟 / 1500 字 / 45 条的聊天段。

### 2) `memories.json`

可选的结构化记忆卡，字段都可以缺省：

- `items[]`：`text`、`about` / `aboutName`、`saidAt` / `at`
- `gists[]`：`text`、`about` 或 `chatId`、`saidAt`
- `profiles{qq: {name, text, style, at}}`
- `insights{chatId: [{text, at}]}`
- `relations[]`：`subj, pred, obj, subjQq, at`
- `styles{chatId: [..]}`
- `shortTerm{qq: {text, at}}`
- `chats{chatId: {vibe, topics, impression, updatedAt}}`

### 3) `seed.jsonl`

手工种子条目，每行：`{"tag": "...", "key": "...", "date": "YYYY-MM-DD", "text": "..."}`。

## 表结构

```sql
entries(id, tag, key, date, text, source, topic)
notes(topic PK, aliases, anchor_id, anchor_key, now_text, next_text, dont_text, updated_at, source)
vec(id PK, model, dim, v BLOB, hash, updated_at)
pending(id PK, created_at, date, text, topic, note, tag, key, next_text, dont_text, aliases,
        source, score, reasons, status, expires_at, decided_at, decided_by, entry_id)
recycle(id PK, orig_table, orig_id, kind, text, topic, payload, recycled_at, purge_after,
        state, cleared_at)
score_adjust(entry_id PK, delta, note, updated_at)
```

- `notes`：每个主题一条。`anchor_id` 指向最新那条原话（`entries.id`）；`anchor_key` 是原话的日期+摘要。备注来源可以是 `notes.py` 或 `add_entry.py`。
- `add_entry.py` 入库会同时追加 `manual_entries.jsonl`，`build.py` 重建时自动补回。
- `build.py` 重建前会读旧库里的 notes、锚点、vec、pending、recycle、score_adjust，重建后按原话内容重新对齐 anchor / entry_id，向量 id 没变的保留（新条目再跑 `python embed.py` 增量补），pending / recycle 整表原样搬回。
- `pending`：擦边待定的原话，`status` = 待定 / 已入库 / 已丢弃，`expires_at` 是保质期（默认 7 天）。
- `recycle`：回收表快照，`state` = 在回收表 / 已清；「已清」只是状态标记，行永远保留，不 DELETE。
- `score_adjust`：手动加减分（`adjust.py entry`），`delta` 是对该条的净修正值；`search.py` 排序时算上并在命中行标 `手动修正 +N`。

## 入库打分（v1.3，权重/分数线可配置）

`score.py` 是纯本地规则打分，`add_entry.py` 自动调用。**权重和分数线在 `score_config.json` 里，默认值只是起点，各家按自己情况自己调权重和分数线**——不同人眼里重要的小事不一样。

| 档位 | 分数（默认） | 动作 |
| --- | --- | --- |
| 过线 | >= `in_threshold`（5） | 入库 `entries` + 同步 `notes` |
| 擦边 | >= `pending_threshold`（4） | 进 `pending` 待定区（不直接进 `entries`） |
| 不入库 | 低于待定线 | 不写库；确实要记加 `--force` |

默认权重（`score_config.json` → `weights`）：

| 类别 key | 含义 | 默认分 | 说明 |
| --- | --- | --- | --- |
| `important_day` | 重要日子 | +5 | 生日 / 纪念日 / 节日 / 过年… |
| `daily_life` | 日常/吃饭 | +5 | 吃饭、白米饭、出门、天气、猫狗… |
| `mood_body` | 心情/身体 | +5 | 累、困、疼、开心、难过、不舒服… |
| `commit` | 约定/安排 | +4 | 约定 / 说好 / 记得 / 提醒… |
| `preference` | 喜好/厌恶 | +4 | 喜欢 / 爱吃 / 讨厌 / 不吃 / 忌口… |
| `date_time` | 日期/时间 | +3 | 今天 / 明天 / 周末 / 几点… |
| `relationship` | 关系/陪伴 | +3 | 我们 / 一起 / 陪我 / 抱抱 / 想你… |
| `important` | 重要/指令 | +3 | 记住 / 重要 / 一定要 / 别忘… |
| `idea` | 想法/主意 | +3 | 想法 / 点子 / 思路 / 想做 / 方案…（干活里的想法也算，不只记进度） |
| `name` | 名字/专名 | +2 | `names.txt`（可选文件）、@某人、引号、叫XX、英文词 |
| `number` | 数字/数量 | +1 | 阿拉伯数字、中文数量词 |
| `long_sentence` | 句子够长 | +1 | 去空白后 >= `len_bonus_min`（默认 6）字 |
| `work` | 干活类 | **0** | 项目 / 进度 / 任务 / 代码 / 改好…默认不加分，只是普通可配置项 |

- 问句、玩笑、闲话/应答直接判 0 分不入库（问句/玩笑不管有没有数字日期都拦；确实要记用 `--force`）。
- 实测（默认配置）：`晚饭吃了白米饭` 6 分（入库）、`今天有点累` 8 分（入库）、`约定周末一起看电影` 11 分（入库）、`v23 接缝改好了` 4 分（待定，干活类 +0，只剩数字 +1、名字 +2、句子够长 +1）——生活类都不输干活类。
- 干活里的想法不会漏：`第四期小课堂想做推荐插件和工具` 7 分（入库，想法/主意 +3、名字 +2、数字 +1、句子够长 +1）、`要不加个想法打分规则吧` 4 分（待定，想法/主意 +3、句子够长 +1）；纯进度句（没有想法词）仍按干活类 +0 走。
- **怎么调**：
  - 直接改 `score_config.json`：`in_threshold` / `pending_threshold` 改分数线；`weights` 改各类分数（可正可负，0 表示不额外加分）；`len_bonus_min` 改长句门槛；`extra_words` 给每类补自己的词，如 `"daily_life": ["遛弯"]`。
  - 或用命令改某一类：`python adjust.py category work set:3 --why "想记干活进度"`（写回配置文件并记日志）。
  - 也可以用环境变量 `MEMORY_SCORE_CONFIG=/path/to/other.json` 指定另一份配置；配置文件缺失或读坏时自动回退内置默认值。
  - 自用版 / 公开版同一套代码：自用版拿不准时 `--ask` 问一句「记不记？」，公开版默认 `auto` 自动不打扰。
- 名字识别可以用同目录可选的 `names.txt`（一行一个名字）；没有这个文件时只靠 `@某人`、引号、`叫XX`、英文词来认。

### 手动加减分（`adjust.py`）

```bash
python adjust.py entry <entries.id> +2 --why "这条对我重要"   # 单条累加 +2
python adjust.py entry <entries.id> set:0                      # 取消这条的手动修正
python adjust.py category work set:3 --why "想记干活进度"      # 改某类权重（写回 score_config.json）
python adjust.py list                                          # 目前被手动改过的条目
python adjust.py log --tail 20                                 # 调整日志
python adjust.py config                                        # 看当前权重/分数线
```

- 每次调整都会往 `adjust_log.jsonl` 追加一行：时间、对象、改前、改后、说明；`--why` 写原因，方便复盘。
- 入库时当场调：`python add_entry.py ... --bonus +2 --why "手动：出门散步想记"`；问句/玩笑/闲话被 0 分拦下的，`--bonus` 不顶掉拦截，要记请用 `--force`。
- `search.py` 排序时会加上 `score_adjust` 里的手动修正，并在命中行标 `手动修正 +N`。

## 什么时候该去翻记忆库（触发规则，参考）

不需要每句都搜。下面这些场景先搜一次（真实部署时可按自己情况增删）：

| 场景 | 例如 | 先搜什么 |
| --- | --- | --- |
| 提到歌名 / 视频名 / 作品名 | 某首歌、某个系列 | 歌名 / 作品名 |
| 提到人名 / 昵称 / 称呼 | 群友、熟人、角色名 | 名字或称呼 |
| 提到旧事 / 「之前」「上次」「那天」 | 上次那个、之前说的 | 时间 / 事件关键词 2~3 个 |
| 约定 / 日程 / 待办 | 明天要发什么、约好的事 | 主题名（先看备注三格） |
| 拿不准、要说「好像」「我记得」「应该是」之前 | 好像说过…、我记得你… | 句子里的实词 |
| 喜好 / 忌口 / 习惯 / 重要日子 | 爱吃什么、生日、讨厌什么 | 对象名 + 喜好词 |

不用搜：普通闲聊、接梗、当下情绪回应、对方刚说过的话（上下文里就有）、搜了也不影响怎么回的。

## 待定区与回收（`pending.py`）

- 待定保质期 `PENDING_TTL_DAYS = 7` 天；`python pending.py sweep` 把过期待定标「已丢弃」并写一条快照进 `recycle`。
- 回收表放 `RECYCLE_KEEP_DAYS = 14` 天后 `sweep` 把 `state` 标成「已清」，数据保留不删。建议每晚存档/定时任务里跑一次 `sweep`。
- `admit <id>` 待定转正时仍走门禁（必须 topic + note，可 待补）；`drop <id>` 丢弃也进回收表。
- 公开版默认 `auto` 自动模式不打扰；想在擦边时问一句「记不记？」加 `--ask` 或 `MEMORY_MODE=ask`。

## 向量联想（可选）

需要一个 OpenAI 兼容的 `/v1/embeddings` 接口，推荐本地服务。配置方式任选一种：

```bash
# 环境变量
export MEMORY_EMBED_URL=http://127.0.0.1:18765/v1/embeddings
export MEMORY_EMBED_TOKEN=...
export MEMORY_EMBED_MODEL=bge-m3
export MEMORY_EMBED_DIM=1024
```

或在同目录放 `embedding-service.json`：

```json
{"url": "http://127.0.0.1:18765/v1/embeddings", "token": "", "model": "bge-m3", "dim": 1024}
```

然后：

```bash
python embed.py            # 增量算向量
python search.py 关键词     # 关键词结果后追加语义联想（默认 top5、相似度 >= 0.45）
python search.py 关键词 --no-vec  # 关掉联想
```

服务不可用、没装 numpy、或者没有配置时，`search.py` 会安静跳过联想段，关键词检索照常工作。

## 检索规则速览

- 关键词出现在 `key` / `text` / `tag` / `date` 的条目才召回；缺词的降权；短条目和「记忆/画像/约定」等类型略优先；`score_adjust` 有手动修正的条目加上修正值。
- 命中主题（主题名、别名、锚原话）时，先打印备注三格；有 `anchor_id` 的主题把最新原话标为「主条」，其余同主题旧原话只留一行「旧原话，见主条」。
- 条目标题后带 `[缺备注]` 说明它所属主题还没有备注或备注仍是「待补」。
- 向量联想段只在关键词没命中的主题里补充，避免和关键词结果重复。
- 虚词过滤：参数里的「为什么 / 怎么 / 是不是 / 那种感觉 / 什么的」等虚词和句尾语气词先剥掉；剥完还有实词就按实词查；只剩虚词时用上一条查过的实词兜底（关键词 + 向量都按上一条来），上一条存在同目录 `.last_search.json`。没有上一条时只提示换个具体的词。

## 脱敏导出

```bash
python sanitize.py --db mem.sqlite --out sample.jsonl
# 可选自定义替换表（人名/昵称 -> 代号）
python sanitize.py --db mem.sqlite --out sample.jsonl --map maps.json
```

自动处理：5~12 位数字（QQ/手机号）、Windows 绝对路径、http(s) 链接、邮箱、@提及。原数据库不会被改动。

## 设计约定

- 原话照记不改；备注是最新的理解，挂在最新原话上。
- 备注三格：`now` 现在到哪 / `next` 下一步 / `dont` 别动。新原话只更新 `now`，`next`/`dont` 不传就保留。
- 入库门禁：`add_entry.py` 缺 `--topic` 或 `--note` 直接拒绝（退出码 2），不裸入库。
- 检索命中主题时，最新备注在前，旧原话沉底。
- 入库打分：过线入库、擦边进待定、不够分不入库；待定有保质期，过期进回收表，回收表不真删。
- 虚词先滤掉再查；只剩虚词用上一条兜底。
- 存记忆和调动记忆分区：存走 `add_entry.py` / `notes.py` / `pending.py` / `adjust.py`，调走 `search.py`；两边靠库表和 jsonl 侧车文件来回传。
- 权重和分数线可配置：默认值只是起点，按自己情况调；手动加减分留日志。

## 版本与变更

### v1.3

- 打分权重、分数线挪进 `score_config.json`（可配置、可回退默认值）；默认面向轻度聊天陪伴，生活类（喜好 / 约定 / 关系 / 重要日子 / 日常 / 心情身体）权重都 ≥ 干活类，干活类默认 0；干活里的想法/点子归 `idea`（+3），不会被一起压掉。
- 新增 `adjust.py`：单条 / 某类手动加减分，日志 `adjust_log.jsonl`；`add_entry.py --bonus` 入库时手动修正。
- 功能分区：存记忆 / 调动记忆两块写进 README。
- 触发规则（什么时候该搜）写进 README 参考表。
- `build.py` 重建保住 `score_adjust`。

### v1.2

- 入库规则打分（入库 / 待定 / 不入库）、待定保质期 + 回收表、虚词过滤 + 上一条兜底、自用 ask / 公开 auto。

## 取舍与优缺点

**现在这套（v1.3）**

- 原话照记 + 备注三格：优点是不丢原话、同一主题一眼看到最新进展；缺点是备注要人（或上层 AI）维护，忘了补就会标 `[缺备注]`。
- 关键词检索：优点是零依赖、可解释、结果稳定；缺点是换个说法就搜不到（所以才有可选的向量联想兜底）。
- 入库门禁（必带 topic + note）：优点是库里不会堆满没头没尾的裸原话；缺点是每条都要多想一步，录入稍慢（可以先写「待补」）。
- 本地向量联想：优点是能靠意思找旧事；缺点是要额外跑嵌入服务，没服务时只剩关键词。
- 可配置打分：优点是各家能按自己在意的事调权重；缺点是默认权重仍是拍脑袋定的起点，前期可能误判，需要跑一段时间复盘再调。
- 手动加减分：优点是个案误判可当场纠正、有日志可查；缺点是手动修正靠自觉，调多了权重会越来越像手工调参。
- 待定保质期 + 回收表：优点是不误删、可反悔；缺点是多了两张表要维护，记得定时跑 `pending.py sweep`。
- 触发规则：优点是提醒该搜的时候搜；缺点是规则表可能漏搜或误搜，需要按实际情况调。
- 自用版 vs 公开版：自用版拿不准时问一句「记不记？」，公开版默认自动决定不打扰。

## 已知问题 / 可能出现的问题

- 打分是关键词规则：同义说法（「有点乏」没被词表覆盖）可能算不进心情/身体类，需要往 `extra_words` 补词或手动加减分。
- 干活类默认 0 分不代表完全不入库：像 `v23 接缝改好了` 仍会因数字、英文词和句子长度拿到 4 分进待定（实测），不是漏判；不想看到可把 `number` / `name` 权重调低或 `drop`。
- 手动修正按 `entries.id` 记；`build.py` 重建时会按原话内容对回新 id，找不到的那条修正会被丢弃（不报错）。
- 触发规则只是参考表，可能漏搜或在不该搜时搜；漏搜/误搜需要按实际复盘再调。
- 待定回收靠 `pending.py sweep` 定时跑，忘了跑就会一直堆在待定区（不会丢，过期只是晚处理）。

## License

MIT
