# deepseek-memory

一个给长期陪伴型 AI / 个人助理用的本地记忆库（v1.2-alpha）。

它不是向量数据库重造轮子，而是把「一个人说过的话、约定、喜好、进展」整理成可查询、可维护的小型 SQLite 记忆层：

- **原话照记不改**：聊天记录、记忆卡、手工录入的原话按时间入库。
- **备注挂最新原话**：同一主题只有一条「备注」，分三格——现在到哪 / 下一步 / 别动；新原话来了只更新「现在到哪」。
- **同一件事取最新**：命中主题时先给备注三格，旧原话沉底。
- **入库门禁**：新原话必须带 `topic` 和备注（备注可先写「待补」），检索时没备注的条目标 `[缺备注]`。
- **可选的本地向量联想**：关键词结果后面追加语义相近的条目；嵌入服务不在就安静跳过。
- **脱敏导出**：`sanitize.py` 把库导出成脱敏 JSONL，方便分享示例或做公开数据集。

## 目录

```
deepseek-memory/
├── build.py        # 从数据源重建 mem.sqlite（保留 notes / 手工入库 / 向量表）
├── notes.py        # 备注三格维护：list / show / set / del
├── add_entry.py    # 受控入库入口（必须带 topic + note）
├── search.py       # 关键词检索 + 备注置顶 + 旧原话沉底 + 可选向量联想
├── embed.py        # 给 entries 算 embedding 存进 vec 表（OpenAI 兼容接口）
├── sanitize.py     # 导出脱敏 JSONL
├── requirements.txt
└── data/
    └── seed.jsonl  # 示例种子数据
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
```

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
```

- `notes`：每个主题一条。`anchor_id` 指向最新那条原话（`entries.id`）；`anchor_key` 是原话的日期+摘要。备注来源可以是 `notes.py` 或 `add_entry.py`。
- `add_entry.py` 入库会同时追加 `manual_entries.jsonl`，`build.py` 重建时自动补回。
- `build.py` 重建前会读旧库里的 notes、锚点和 vec，重建后按原话内容重新对齐 anchor，向量 id 没变的保留（新条目再跑 `python embed.py` 增量补）。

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

- 关键词出现在 `key` / `text` / `tag` / `date` 的条目才召回；缺词的降权；短条目和「记忆/画像/约定」等类型略优先。
- 命中主题（主题名、别名、锚原话）时，先打印备注三格；有 `anchor_id` 的主题把最新原话标为「主条」，其余同主题旧原话只留一行「旧原话，见主条」。
- 条目标题后带 `[缺备注]` 说明它所属主题还没有备注或备注仍是「待补」。
- 向量联想段只在关键词没命中的主题里补充，避免和关键词结果重复。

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

## 取舍与优缺点

**现在这套（v1.2-alpha）**

- 原话照记 + 备注三格：优点是不丢原话、同一主题一眼看到最新进展；缺点是备注要人（或上层 AI）维护，忘了补就会标 `[缺备注]`。
- 关键词检索：优点是零依赖、可解释、结果稳定；缺点是换个说法就搜不到（所以才有可选的向量联想兜底）。
- 入库门禁（必带 topic + note）：优点是库里不会堆满没头没尾的裸原话；缺点是每条都要多想一步，录入稍慢（可以先写「待补」）。
- 本地向量联想：优点是能靠意思找旧事；缺点是要额外跑嵌入服务，没服务时只剩关键词。

**下一步（计划中，尚未实现）**

- **入库打分**：规则给分（带名字 / 数字 / 日期 / 约定 / 喜好加分；问句 / 玩笑 / 闲话不加分），过线入库、擦边进「待定」。优点：自动过滤闲话，不用每条都纠结；缺点：权重和分数线要拿真实数据调，先定死跑一周再复盘，前期可能误判。
- **待定保质期 + 回收表**：擦边条目先放待定区，超时标「已丢弃」或挪进回收表，过一两周再清，不直接真删。优点：不误删、可反悔；缺点：多一套状态要维护，回收表也得定期打扫。
- **自用版 vs 公开版**：自用版拿不准可以问主人「记不记」；给别人用的版本自动决定、不打扰人。优点：体验好；缺点：自动模式少了人把关，阈值要更保守。

## License

MIT
