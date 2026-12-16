# -*- coding: utf-8 -*-
"""记忆系统 v1.2-alpha 入库入口（新原话必带主题和备注，不许裸入库）

用法:
  python add_entry.py --topic <主题> --note <备注> --text <原话>
                      [--tag 原话] [--key <检索key>] [--date YYYY-MM-DD]
                      [--next <下一步>] [--dont <别动>] [--aliases <别名,逗号分隔>]
                      [--source manual]

规矩:
  --topic 和 --note 都必填；备注可以先写「待补」。
  新条目写进 entries（带 topic 列），同时更新 notes 同名主题：
    - 主题不存在 -> 新建备注，now_text=--note
    - 主题已存在 -> 只更新「现在到哪」(now_text=--note) 并换锚到新原话；next/dont 不传就照旧
  写进去的原话同时追加到 manual_entries.jsonl，build.py 重建 entries 时会带上它，
  notes 也不会被冲掉。
"""
import sqlite3, os, sys, re, json, datetime

sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "mem.sqlite")
MANUAL = os.path.join(HERE, "manual_entries.jsonl")
TZ = datetime.timezone(datetime.timedelta(hours=8))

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
            if i + 1 >= len(args):
                reject(f"--{k} 后面缺值")
            v = args[i + 1]
            i += 2
        k = k.strip()
        if k not in ("topic", "note", "text", "tag", "key", "date", "next", "dont", "aliases", "source"):
            reject(f"不认识的参数: --{k}")
        opts[k] = v
    return opts


def ensure_schema(conn):
    conn.execute(ENTRIES_SCHEMA)
    conn.execute(NOTES_SCHEMA)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(entries)").fetchall()]
    if "topic" not in cols:
        conn.execute("ALTER TABLE entries ADD COLUMN topic TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_entries_topic ON entries(topic)")


def add_entry(topic, text, note, tag="原话", key=None, date=None, next_text=None,
              dont_text=None, aliases=None, source="manual"):
    topic = (topic or "").strip()
    text = (text or "").strip()
    note = (note or "").strip()
    if not topic:
        reject("缺少 --topic（主题）")
    if not text:
        reject("缺少 --text（原话正文）")
    if not note:
        reject("缺少 --note（备注；可以先写 待补）")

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


def main():
    opts = parse_args(sys.argv[1:])
    if "topic" not in opts:
        reject("缺少 --topic（主题）")
    if "note" not in opts:
        reject("缺少 --note（备注；可以先写 待补）")
    eid, anchor_key = add_entry(
        topic=opts.get("topic"), text=opts.get("text"), note=opts.get("note"),
        tag=opts.get("tag", "原话"), key=opts.get("key"), date=opts.get("date"),
        next_text=opts.get("next"), dont_text=opts.get("dont"), aliases=opts.get("aliases"),
        source=opts.get("source", "manual"),
    )
    print(f"已入库 entries id={eid} · 主题【{opts.get('topic').strip()}】")
    print(f"备注：{opts.get('note').strip()}")
    print(f"最新原话：{anchor_key}")


if __name__ == "__main__":
    main()
