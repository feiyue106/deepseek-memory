# -*- coding: utf-8 -*-
"""记忆系统 v1.2-alpha 备注维护（notes 表，和 entries 同库不同表）

用法:
  python notes.py list
  python notes.py show <topic>
  python notes.py set <topic> [now=...] [next=...] [dont=...] [quote=...] [anchor=<entries.id>] [aliases=...] [source=...]

规矩（设计约定）:
  原话照记不改；备注挂在最新那条原话上，旧原话沉底。
  备注三格：现在到哪(now) / 下一步(next) / 别动(dont)。
  来了新原话只更新「现在到哪」(now=)，next/dont 不传就照旧。
  quote= 写最新原话（带日期，例: "12-16 13:13 明天12点发小课堂"）；
  anchor=<id> 把备注锚到 entries 里的一条原话上（会自动带上日期和原话）。
  set 一个不存在的 topic 就是新建。
  新原话入库走 add_entry.py（必须带 topic 和备注，不许裸入库）；备注缺/还是「待补」的，search.py 会标 [缺备注]。
"""
import sqlite3, os, sys, re, datetime

sys.stdout.reconfigure(encoding="utf-8")
DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mem.sqlite")
TZ = datetime.timezone(datetime.timedelta(hours=8))

SCHEMA = """CREATE TABLE IF NOT EXISTS notes(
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


def connect():
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    conn.execute(SCHEMA)
    return conn


def now_str():
    return datetime.datetime.now(TZ).strftime("%Y-%m-%d %H:%M")


def load_notes(conn=None):
    own = conn is None
    if own:
        conn = connect()
    try:
        has = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='notes'"
        ).fetchone()
        if not has:
            return []
        return [dict(r) for r in conn.execute("SELECT * FROM notes ORDER BY topic").fetchall()]
    finally:
        if own:
            conn.close()


def alias_list(note):
    raw = [note.get("topic") or ""] + re.split(r"[,，、;；]", note.get("aliases") or "")
    out = []
    for a in raw:
        a = a.strip().lower()
        if a and a not in out:
            out.append(a)
    return out


def row_haystack(r):
    return ((r["key"] or "") + " " + (r["text"] or "") + " " + (r["tag"] or "")).lower()


def note_direct(note, tokens):
    """关键词直接点到主题名/别名/锚原话"""
    al = alias_list(note)
    for t in tokens:
        tl = t.lower()
        for a in al:
            if a in tl or (len(tl) >= 2 and tl in a):
                return True
        if note.get("anchor_key") and tl in note["anchor_key"].lower():
            return True
    return False


def note_matches(note, tokens, rows=()):
    """关键词直接点到主题/别名/锚原话，或命中的原话条目里出现主题别名"""
    al = alias_list(note)
    for t in tokens:
        tl = t.lower()
        for a in al:
            if a in tl or (len(tl) >= 2 and tl in a):
                return True
        if note.get("anchor_key") and tl in note["anchor_key"].lower():
            return True
    for r in rows:
        hay = row_haystack(r)
        if any(a in hay for a in al):
            return True
    return False


def row_belongs(note, r):
    hay = row_haystack(r)
    return any(a in hay for a in alias_list(note))


def get_note(topic, conn=None):
    own = conn is None
    if own:
        conn = connect()
    try:
        has = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='notes'"
        ).fetchone()
        if not has:
            return None
        r = conn.execute("SELECT * FROM notes WHERE topic=?", (topic,)).fetchone()
        return dict(r) if r else None
    finally:
        if own:
            conn.close()


PLACEHOLDER = "待补"


def note_missing(note):
    """备注没有内容、或者「现在到哪」还是「待补」-> 算缺备注"""
    if not note:
        return True
    now = (note.get("now_text") or "").strip()
    return (not now) or now == PLACEHOLDER


def format_note(note, conn=None, indent=""):
    """输出备注三格（给 search.py 和 show 共用）"""
    lines = []
    flag = "  [缺备注]" if note_missing(note) else ""
    lines.append(f"{indent}━━ 备注【{note['topic']}】更新 {note.get('updated_at') or '—'} · 来源 {note.get('source') or '—'} ━━{flag}")
    lines.append(f"{indent}  现在到哪：{note.get('now_text') or '—'}")
    lines.append(f"{indent}  下一步：{note.get('next_text') or '—'}")
    lines.append(f"{indent}  别动：{note.get('dont_text') or '—'}")
    if note.get("anchor_id"):
        lines.append(f"{indent}  锚：entries id={note['anchor_id']}")
    if note.get("anchor_key"):
        lines.append(f"{indent}  最新原话：{note['anchor_key']}")
    elif not note.get("anchor_id"):
        lines.append(f"{indent}  最新原话：待补充")
    if note.get("aliases"):
        lines.append(f"{indent}  别名：{note['aliases']}")
    return "\n".join(lines)


def set_note(topic, fields, source="notes.py"):
    conn = connect()
    cur = get_note(topic, conn)
    data = cur or {
        "topic": topic, "aliases": topic, "anchor_id": None, "anchor_key": None,
        "now_text": "", "next_text": "", "dont_text": "", "updated_at": "", "source": source,
    }
    changed = False
    if "aliases" in fields:
        data["aliases"] = fields["aliases"]; changed = True
    if "anchor" in fields:
        aid = int(fields["anchor"])
        row = conn.execute("SELECT * FROM entries WHERE id=?", (aid,)).fetchone()
        if not row:
            conn.close()
            raise SystemExit(f"entries 里没有 id={aid}")
        data["anchor_id"] = aid
        data["anchor_key"] = f"{row['date'] or '—'} {(row['text'] or '').splitlines()[0][:60]}"
        changed = True
    if "quote" in fields:
        data["anchor_id"] = None
        data["anchor_key"] = fields["quote"]
        changed = True
    for k, col in (("now", "now_text"), ("next", "next_text"), ("dont", "dont_text")):
        if k in fields:
            data[col] = fields[k]; changed = True
    if "source" in fields:
        data["source"] = fields["source"]; changed = True
    if data["source"] == "notes.py" and "source" not in fields:
        data["source"] = "notes.py"
    if changed:
        data["updated_at"] = now_str()
        conn.execute(
            """INSERT OR REPLACE INTO notes(topic,aliases,anchor_id,anchor_key,now_text,next_text,dont_text,updated_at,source)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            (data["topic"], data["aliases"], data["anchor_id"], data["anchor_key"],
             data["now_text"], data["next_text"], data["dont_text"], data["updated_at"], data["source"]),
        )
        conn.commit()
    conn.close()
    return data


def main():
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help", "help"):
        print(__doc__.strip())
        return
    cmd = args[0]
    if cmd == "list":
        notes = load_notes()
        if not notes:
            print("还没有备注")
            return
        for n in notes:
            print(f"【{n['topic']}】 更新 {n['updated_at']} · {n['source']}")
            print(f"  现在到哪：{n['now_text'] or '—'}")
            print(f"  下一步：{n['next_text'] or '—'}")
            print(f"  别动：{n['dont_text'] or '—'}")
            print(f"  原话：{n['anchor_key'] or ('entries id=' + str(n['anchor_id']) if n['anchor_id'] else '待补充')}")
        return
    if cmd == "show":
        if len(args) < 2:
            raise SystemExit("用法: python notes.py show <topic>")
        n = get_note(args[1])
        if not n:
            raise SystemExit(f"没有备注: {args[1]}")
        print(format_note(n))
        return
    if cmd == "del":
        if len(args) < 2:
            raise SystemExit("用法: python notes.py del <topic>")
        conn = connect()
        cur = conn.execute("DELETE FROM notes WHERE topic=?", (args[1],))
        conn.commit()
        conn.close()
        print(f"已删除 {args[1]}" if cur.rowcount else f"没有备注: {args[1]}")
        return
    if cmd == "set":
        if len(args) < 2:
            raise SystemExit("用法: python notes.py set <topic> [now=...] [next=...] [dont=...] [quote=...] [anchor=<id>] [aliases=...] [source=...]")
        topic = args[1]
        fields = {}
        for a in args[2:]:
            if "=" not in a:
                raise SystemExit(f"看不懂参数: {a}（要 key=value，值里有空格就用引号括起来）")
            k, v = a.split("=", 1)
            k = k.strip()
            if k not in ("now", "next", "dont", "quote", "anchor", "aliases", "source"):
                raise SystemExit(f"不认识的字段: {k}")
            fields[k] = v
        if not fields:
            raise SystemExit("至少给一个字段，比如 now=...")
        data = set_note(topic, fields)
        print("已写入")
        print(format_note(data))
        return
    raise SystemExit(f"不认识的命令: {cmd}（可用 list / show / set）")


if __name__ == "__main__":
    main()
