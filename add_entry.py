# -*- coding: utf-8 -*-
"""记忆系统 v1.3 入库入口（门禁 + 规则打分 + 手动修正）

用法:
  python add_entry.py --topic <主题> --note <备注> --text <原话>
                      [--tag 原话] [--key <检索key>] [--date YYYY-MM-DD]
                      [--next <下一步>] [--dont <别动>] [--aliases <别名,逗号分隔>]
                      [--source manual] [--force] [--ask|--auto]
                      [--bonus +N|-N] [--why "为什么手动调"]

规矩:
  --topic 和 --note 都必填；备注可以先写「待补」。
  规则打分（score.py，权重和分数线在 score_config.json，可自己改）:
    >= in_threshold（默认 5） 过线 -> 入库 entries，并同步 notes（新主题新建备注，老主题只更新「现在到哪」+换锚）
    >= pending_threshold（默认 4） 擦边 -> 进 pending 待定区（有保质期，不直接进 entries）
    低于待定线  不入库（问句/玩笑/闲话不加分）；确实要记就加 --force
  --bonus：对这一次入库打分手动加分/扣分（例如规则没认出来的日常小事 --bonus +2），
           并记进 adjust_log.jsonl；对已入库的条目用 adjust.py entry <id> <+N|-N>。
  待定默认自动模式（不打扰）：只记待定，不问，到期由 pending.py sweep 回收；
  想在拿不准时问一句「记不记？」就加 --ask（或环境变量 MEMORY_MODE=ask）。
  --force：跳过打分直接入库。
  写进 entries 的原话同时追加到 manual_entries.jsonl，build.py 重建时补回；
  notes 锚点指向最新原话，build.py 重建时也保得住。
"""
import sqlite3, os, sys, re, json, datetime

sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "mem.sqlite")
MANUAL = os.path.join(HERE, "manual_entries.jsonl")
TZ = datetime.timezone(datetime.timedelta(hours=8))

DEFAULT_MODE = "auto"  # 默认自动不打扰；想拿不准时问一句：--ask 或 MEMORY_MODE=ask

USAGE = __doc__.strip()

ENTRIES_SCHEMA = """CREATE TABLE IF NOT EXISTS entries(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tag TEXT NOT NULL,
  key TEXT NOT NULL,
  date TEXT,
  text TEXT NOT NULL,
  source TEXT,
  topic TEXT
)"""

NOTES_SCHEMA = """CREATE TABLE IF NOT EXISTS notes(
  topic TEXT PRIMARY KEY,
  aliases TEXT,
  anchor_id INTEGER,
  anchor_key TEXT,
  now_text TEXT,
  next_text TEXT,
  dont_text TEXT,
  updated_at TEXT,
  source TEXT
)"""

FLAGS = ("force", "auto", "ask")


def now_str():
    return datetime.datetime.now(TZ).strftime("%Y-%m-%d %H:%M")


def today_str():
    return datetime.datetime.now(TZ).strftime("%Y-%m-%d")


def reject(msg):
    sys.stderr.write("拒绝入库：" + msg + "\n\n" + USAGE + "\n")
    raise SystemExit(2)


def parse_args(args):
    opts = {}
    i = 0
    while i < len(args):
        a = args[i]
        if a in ("-h", "--help", "help"):
            print(USAGE)
            raise SystemExit(0)
        if not a.startswith("--"):
            reject(f"看不懂的参数: {a}（要 --key value 形式，值里有空格就用引号括起来）")
        if "=" in a:
            k, v = a[2:].split("=", 1)
            i += 1
        else:
            k = a[2:]
            if k in FLAGS:
                opts[k] = True
                i += 1
                continue
            if i + 1 >= len(args):
                reject(f"--{k} 后面缺值")
            v = args[i + 1]
            i += 2
        k = k.strip()
        if k not in ("topic", "note", "text", "tag", "key", "date", "next", "dont", "aliases", "source",
                     "bonus", "why"):
            reject(f"不认识的参数: --{k}")
        opts[k] = v
    return opts


def resolve_mode(opts=None, mode=None):
    """返回 'ask'（自用，拿不准会问）或 'auto'（不打扰）。"""
    opts = opts or {}
    if mode in ("ask", "auto"):
        return mode
    if opts.get("ask"):
        return "ask"
    if opts.get("auto"):
        return "auto"
    env = (os.environ.get("MEMORY_MODE") or "").strip().lower()
    if env in ("ask", "auto"):
        return env
    return DEFAULT_MODE


def ensure_schema(conn):
    conn.execute(ENTRIES_SCHEMA)
    conn.execute(NOTES_SCHEMA)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(entries)").fetchall()]
    if "topic" not in cols:
        conn.execute("ALTER TABLE entries ADD COLUMN topic TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_entries_topic ON entries(topic)")


def store_entry(topic, text, note, tag="原话", key=None, date=None, next_text=None,
                dont_text=None, aliases=None, source="manual"):
    """真正写进 entries + notes + manual_entries.jsonl（不做打分）。返回 (eid, anchor_key)。"""
    tag = (tag or "原话").strip() or "原话"
    key = (key or topic).strip() or topic
    date = (date or today_str()).strip()
    source = (source or "manual").strip() or "manual"
    first_line = text.splitlines()[0][:60]
    anchor_key = f"{date} {first_line}"

    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    ensure_schema(conn)
    cur = conn.execute(
        "INSERT INTO entries(tag,key,date,text,source,topic) VALUES(?,?,?,?,?,?)",
        (tag, key, date, text, source, topic),
    )
    eid = cur.lastrowid

    got = conn.execute("SELECT * FROM notes WHERE topic=?", (topic,)).fetchone()
    ts = now_str()
    if got:
        data = dict(got)
        data["now_text"] = note
        data["anchor_id"] = eid
        data["anchor_key"] = anchor_key
        data["next_text"] = data.get("next_text") or "" if next_text is None else next_text
        data["dont_text"] = data.get("dont_text") or "" if dont_text is None else dont_text
        if aliases is not None:
            data["aliases"] = aliases
        data["updated_at"] = ts
        data["source"] = "add_entry.py"
        conn.execute(
            """INSERT OR REPLACE INTO notes(topic,aliases,anchor_id,anchor_key,now_text,next_text,dont_text,updated_at,source)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            (data["topic"], data.get("aliases") or topic, data["anchor_id"], data["anchor_key"],
             data["now_text"], data["next_text"], data["dont_text"], data["updated_at"], data["source"]),
        )
    else:
        conn.execute(
            """INSERT OR REPLACE INTO notes(topic,aliases,anchor_id,anchor_key,now_text,next_text,dont_text,updated_at,source)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            (topic, aliases if aliases is not None else topic, eid, anchor_key,
             note, next_text or "", dont_text or "", ts, "add_entry.py"),
        )
    conn.commit()
    conn.close()

    # 侧车文件：build.py 重建 entries 时从这里把手工入库的原话补回去
    with open(MANUAL, "a", encoding="utf-8") as f:
        f.write(json.dumps({
            "tag": tag, "key": key, "date": date, "text": text, "source": source, "topic": topic,
        }, ensure_ascii=False) + "\n")
    return eid, anchor_key


def format_score(sr):
    parts = []
    for x in sr.get("reasons", []):
        extra = ("=" + x["hit"]) if x.get("hit") and x["rule"] != "手动修正" else ""
        label = x.get("label") or x.get("rule") or "?"
        d = x.get("delta", 0)
        try:
            dtxt = f"{int(d):+d}" if float(d).is_integer() else f"{float(d):+g}"
        except Exception:
            dtxt = str(d)
        parts.append(f"{label}{extra} {dtxt}")
    detail = " ; ".join(parts)
    if sr.get("blocked"):
        detail = (detail + " · " if detail else "") + sr["blocked"]
    return detail or "—"


def add_entry(topic, text, note, tag="原话", key=None, date=None, next_text=None,
              dont_text=None, aliases=None, source="manual", force=False, bonus=0, why=""):
    """门禁 + 打分路由。返回 dict:
       {verdict:'入库'|'待定'|'不入库', id, anchor_key, pending_id, expires_at, score}
    """
    topic = (topic or "").strip()
    text = (text or "").strip()
    note = (note or "").strip()
    if not topic:
        reject("缺少 --topic（主题）")
    if not text:
        reject("缺少 --text（原话正文）")
    if not note:
        reject("缺少 --note（备注；可以先写 待补）")

    import score as score_mod
    cfg = score_mod.load_config()
    sr = score_mod.score_text(text, config=cfg)
    bonus = bonus or 0
    if bonus:
        if sr.get("blocked") and not force:
            # 问句/玩笑/闲话被 0 分拦下的，手动加分不顶掉拦截；要记请用 --force
            sr = dict(sr)
            sr["reasons"] = list(sr.get("reasons", [])) + [
                {"rule": "手动修正", "label": "手动修正", "delta": bonus, "hit": why or None}]
        else:
            total = sr["score"] + bonus
            total = int(total) if float(total).is_integer() else round(float(total), 4)
            if total >= cfg.get("in_threshold", 5):
                verdict = "入库"
            elif total >= cfg.get("pending_threshold", 4):
                verdict = "待定"
            else:
                verdict = "不入库"
            sr = dict(sr)
            sr["score"] = total
            sr["verdict"] = verdict
            sr["reasons"] = list(sr.get("reasons", [])) + [
                {"rule": "手动修正", "label": "手动修正", "delta": bonus, "hit": why or None}]
    if force:
        sr = dict(sr)
        sr["verdict"] = "入库"
        sr["blocked"] = ""
        sr["reasons"] = list(sr.get("reasons", [])) + [{"rule": "强制入库", "label": "强制入库", "delta": 0}]

    if sr["verdict"] == "入库":
        eid, anchor_key = store_entry(
            topic, text, note, tag=tag, key=key, date=date,
            next_text=next_text, dont_text=dont_text, aliases=aliases, source=source,
        )
        if bonus:
            try:
                import adjust as adjust_mod
                adjust_mod.adjust_entry(eid, f"set:{bonus}", why=why or "add_entry --bonus")
            except Exception as e:
                sys.stderr.write(f"[warn] 记手动修正日志失败: {e}\n")
        return {"verdict": "入库", "id": eid, "anchor_key": anchor_key, "score": sr, "bonus": bonus}

    if sr["verdict"] == "待定":
        import pending as pending_mod
        pid, expires_at = pending_mod.add_pending(
            text=text, result=sr, topic=topic, note=note, tag=tag, key=key, date=date,
            next_text=next_text, dont_text=dont_text, aliases=aliases, source=source,
            conn=None,
        )
        if bonus:
            try:
                import adjust as adjust_mod
                adjust_mod.append_log({"scope": "new", "topic": topic, "text": text, "bonus": bonus,
                                       "verdict": "待定", "pending_id": pid, "why": why or "",
                                       "at": adjust_mod.now_str()})
            except Exception:
                pass
        return {"verdict": "待定", "pending_id": pid, "expires_at": expires_at, "score": sr, "bonus": bonus}

    if bonus:
        try:
            import adjust as adjust_mod
            adjust_mod.append_log({"scope": "new", "topic": topic, "text": text, "bonus": bonus,
                                   "verdict": "不入库", "why": why or "", "at": adjust_mod.now_str()})
        except Exception:
            pass
    return {"verdict": "不入库", "score": sr, "bonus": bonus}


def main():
    opts = parse_args(sys.argv[1:])
    if "topic" not in opts:
        reject("缺少 --topic（主题）")
    if "note" not in opts:
        reject("缺少 --note（备注；可以先写 待补）")
    topic = opts.get("topic").strip()
    text = (opts.get("text") or "").strip()
    note = opts.get("note").strip()
    bonus = 0
    if "bonus" in opts:
        try:
            bonus = float(opts["bonus"])
            if bonus.is_integer():
                bonus = int(bonus)
        except ValueError:
            reject(f"--bonus 要数字（例：--bonus +2 或 --bonus -1），收到: {opts['bonus']}")
    res = add_entry(
        topic=topic, text=text, note=note,
        tag=opts.get("tag", "原话"), key=opts.get("key"), date=opts.get("date"),
        next_text=opts.get("next"), dont_text=opts.get("dont"), aliases=opts.get("aliases"),
        source=opts.get("source", "manual"), force=bool(opts.get("force")),
        bonus=bonus, why=opts.get("why", ""),
    )
    mode = resolve_mode(opts)
    sr = res["score"]
    if res["verdict"] == "入库":
        print(f"已入库 entries id={res['id']} · 主题【{topic}】")
        print(f"备注：{note}")
        print(f"最新原话：{res['anchor_key']}")
        print(f"规则打分：{sr['score']} 分（{format_score(sr)}）")
    elif res["verdict"] == "待定":
        print(f"已进待定 pending id={res['pending_id']}（规则打分 {sr['score']} 分：{format_score(sr)}）"
              f" · 保质期到 {res['expires_at']}")
        print(f"主题【{topic}】原话：{text}")
        if mode == "ask":
            print(f"【拿不准】这条记不记？")
            print(f"  记  → python pending.py admit {res['pending_id']}")
            print(f"  不记 → python pending.py drop {res['pending_id']}")
        else:
            print("（自动模式：先放待定，不问了；到期没处理会自动标已丢弃进回收表）")
    else:
        print(f"不入库：规则打分 {sr['score']} 分（{format_score(sr)}）")
        print(f"原话：{text}")
        print("确实要记就加 --force 强制入库")


if __name__ == "__main__":
    main()
