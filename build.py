# -*- coding: utf-8 -*-
"""从数据源重建 mem.sqlite（entries 表）

用法:
  python build.py [--src DIR] [--out DB]

数据源目录（默认 ./data）下按需放：
  chatlog/*.jsonl   聊天流水，每行 {"chatId","who","t","text"}（t 为毫秒时间戳）
  memories.json     记忆卡，结构见 README（items/gists/profiles/... 均可缺省）
  seed.jsonl        种子条目，每行 {"tag","key","date","text"}

重建时会保留：
  - notes 备注表（原样写回）
  - manual_entries.jsonl 中手工入库的原话（add_entry.py 写入）
  - notes 的 anchor 按原话内容重新对回新 entries
  - vec 向量表（id 没变的不重算）
  - pending 待定区 / recycle 回收表 / score_adjust 手动加减分表（整表原样搬回）
"""
import json, glob, os, sqlite3, datetime, sys, time, argparse

BASE = os.path.dirname(os.path.abspath(__file__))
TZ = datetime.timezone(datetime.timedelta(hours=8))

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
VEC_SCHEMA = """CREATE TABLE IF NOT EXISTS vec(
  id INTEGER PRIMARY KEY,
  model TEXT NOT NULL,
  dim INTEGER NOT NULL,
  v BLOB NOT NULL,
  hash TEXT,
  updated_at TEXT
)"""


def day_of(ms):
    return datetime.datetime.fromtimestamp(ms / 1000, TZ).strftime("%Y-%m-%d")


def hm_of(ms):
    return datetime.datetime.fromtimestamp(ms / 1000, TZ).strftime("%H:%M")


def chat_label(chat_id):
    if chat_id.startswith("group:"):
        return "群聊" + chat_id.split(":", 1)[1]
    if chat_id.startswith("private:"):
        return "私聊" + chat_id.split(":", 1)[1]
    return chat_id


def collect(src_dir):
    rows = []  # (tag, key, date, text, source)
    chat_total = chunk_total = seed_n = mem_n = 0
    NOISE = {"[图片]", "[动画表情]", "[表情]", "[语音]", "[视频]", ""}

    # ---------- 1. chat logs -> daily chunks per chat ----------
    for f in sorted(glob.glob(os.path.join(src_dir, "chatlog", "*.jsonl"))):
        day = os.path.basename(f)[:10]
        by_chat = {}
        for line in open(f, encoding="utf-8"):
            line = line.strip()
            if not line:
                continue
            try:
                o = json.loads(line)
            except Exception:
                continue
            by_chat.setdefault(o.get("chatId", "?"), []).append(o)
        for cid, msgs in by_chat.items():
            msgs.sort(key=lambda x: x.get("t", 0))
            buf, start_t, chars = [], None, 0

            def flush():
                nonlocal chunk_total
                if not buf:
                    return
                lines = [f"{hm_of(m['t'])} {m.get('who', '?')}: {m.get('text', '')}" for m in buf]
                speakers = []
                for m in buf:
                    w = m.get("who", "?")
                    if w not in speakers:
                        speakers.append(w)
                text = "\n".join(lines)
                key = chat_label(cid) + " " + ",".join(speakers[:4]) + " " + day
                rows.append(("聊天", key, day, text, "chatlog/" + os.path.basename(f)))
                chunk_total += 1

            for o in msgs:
                t = o.get("t", 0)
                txt = (o.get("text") or "").strip()
                chat_total += 1
                if start_t is not None and (t - start_t > 30 * 60 * 1000 or chars > 1500 or len(buf) >= 45):
                    flush()
                    buf, start_t, chars = [], None, 0
                if txt in NOISE:
                    continue
                if start_t is None:
                    start_t = t
                buf.append(o)
                chars += len(txt) + 20
            flush()

    # ---------- 2. seed ----------
    seed_path = os.path.join(src_dir, "seed.jsonl")
    if os.path.exists(seed_path):
        for line in open(seed_path, encoding="utf-8"):
            line = line.strip()
            if not line:
                continue
            o = json.loads(line)
            rows.append((o.get("tag", "种子"), o.get("key", ""), o.get("date", ""), o.get("text", ""), "seed"))
            seed_n += 1

    # ---------- 3. memory cards ----------
    mem_path = os.path.join(src_dir, "memories.json")
    if os.path.exists(mem_path):
        m = json.load(open(mem_path, encoding="utf-8"))
        for it in m.get("items", []):
            t = it.get("saidAt") or it.get("at") or 0
            txt = (it.get("text") or "").strip()
            if txt:
                key = it.get("aboutName") or (it.get("about") or "")
                rows.append(("记忆", key, day_of(t) if t else "", txt, "memories.json:items"))
                mem_n += 1
        for g in m.get("gists", []):
            t = g.get("saidAt") or g.get("at") or 0
            txt = (g.get("text") or "").strip()
            if txt:
                rows.append(("摘要", g.get("about") or chat_label(g.get("chatId", "")), day_of(t) if t else "", txt, "memories.json:gists"))
                mem_n += 1
        for qq, p in (m.get("profiles") or {}).items():
            t = p.get("at") or 0
            name = p.get("name") or qq
            txt = (p.get("text") or "").strip()
            if p.get("style"):
                txt += (("；" if txt else "") + "说话风格：" + p["style"])
            if txt:
                rows.append(("画像", name, day_of(t) if t else "", txt, "memories.json:profiles:" + str(qq)))
                mem_n += 1
        for qid, arr in (m.get("insights") or {}).items():
            for it in arr:
                t = it.get("at") or 0
                txt = (it.get("text") or "").strip()
                if txt:
                    rows.append(("洞见", chat_label(qid), day_of(t) if t else "", txt, "memories.json:insights"))
                    mem_n += 1
        for r in m.get("relations") or []:
            t = r.get("at") or 0
            txt = f"{r.get('subj','')} {r.get('pred','')} {r.get('obj','')}"
            rows.append(("关系", r.get("subjQq") or r.get("subj") or "", day_of(t) if t else "", txt, "memories.json:relations"))
            mem_n += 1
        for qid, arr in (m.get("styles") or {}).items():
            if arr:
                rows.append(("风格", chat_label(qid), "", "；".join(arr), "memories.json:styles"))
                mem_n += 1
        for qq, st in (m.get("shortTerm") or {}).items():
            txt = (st.get("text") or "").strip()
            if txt:
                t = st.get("at") or 0
                rows.append(("短期", "私聊" + str(qq), day_of(t) if t else "", txt, "memories.json:shortTerm"))
                mem_n += 1
        for cid, c in (m.get("chats") or {}).items():
            parts = [f"{k}:{c[k]}" for k in ("vibe", "topics", "impression") if c.get(k)]
            if parts:
                t = c.get("updatedAt") or 0
                rows.append(("会话印象", chat_label(cid), day_of(t) if t else "", "；".join(parts), "memories.json:chats"))
                mem_n += 1

    stats = {"chat_messages": chat_total, "chat_chunks": chunk_total, "seed": seed_n, "memory_cards": mem_n}
    return rows, stats


def dump_table(c0, name):
    """把 pending / recycle 这类整表原样抄出来（表结构 + 全部行），重建后原样写回。"""
    try:
        sql = c0.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()
        if not sql or not sql[0]:
            return None
        cols = [r[1] for r in c0.execute("PRAGMA table_info(%s)" % name).fetchall()]
        rows = c0.execute("SELECT * FROM %s" % name).fetchall()
        return {"sql": sql[0], "cols": cols, "rows": rows}
    except Exception:
        return None


def save_old(out):
    old_notes, old_anchor_rows, old_vec = [], {}, []
    old_pending = old_recycle = None
    old_score_adjust = []
    if os.path.exists(out):
        try:
            c0 = sqlite3.connect(out)
            old_notes = c0.execute(
                "SELECT topic,aliases,anchor_id,anchor_key,now_text,next_text,dont_text,updated_at,source FROM notes"
            ).fetchall()
            for (aid,) in c0.execute("SELECT anchor_id FROM notes WHERE anchor_id IS NOT NULL"):
                r = c0.execute("SELECT tag,key,date,text,source FROM entries WHERE id=?", (aid,)).fetchone()
                if r:
                    old_anchor_rows[aid] = r
            try:
                old_vec = c0.execute("SELECT id,model,dim,v,hash,updated_at FROM vec").fetchall()
            except Exception:
                old_vec = []
            old_pending = dump_table(c0, "pending")
            old_recycle = dump_table(c0, "recycle")
            try:
                old_score_adjust = c0.execute(
                    "SELECT a.entry_id,a.delta,a.note,a.updated_at,e.tag,e.key,e.date,e.text,e.source "
                    "FROM score_adjust a JOIN entries e ON e.id=a.entry_id"
                ).fetchall()
            except Exception:
                old_score_adjust = []
            c0.close()
        except Exception:
            old_notes, old_anchor_rows, old_vec = [], {}, []
            old_pending = old_recycle = None
            old_score_adjust = []
    return old_notes, old_anchor_rows, old_vec, old_pending, old_recycle, old_score_adjust


def main():
    ap = argparse.ArgumentParser(description="从数据源重建 mem.sqlite")
    ap.add_argument("--src", default=os.path.join(BASE, "data"), help="数据源目录（默认 ./data）")
    ap.add_argument("--out", default=os.path.join(BASE, "mem.sqlite"), help="输出数据库路径")
    a = ap.parse_args()

    rows, stats = collect(a.src)
    OUT = a.out
    MANUAL = os.path.join(BASE, "manual_entries.jsonl")
    old_notes, old_anchor_rows, old_vec, old_pending, old_recycle, old_score_adjust = save_old(OUT)

    if os.path.exists(OUT):
        for _ in range(40):
            try:
                os.remove(OUT)
                break
            except PermissionError:
                time.sleep(0.25)
        else:
            raise SystemExit("删不掉旧的 mem.sqlite（被别的程序占着？关掉再跑）")

    conn = sqlite3.connect(OUT)
    conn.execute("""CREATE TABLE entries(
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      tag TEXT NOT NULL,
      key TEXT NOT NULL,
      date TEXT,
      text TEXT NOT NULL,
      source TEXT,
      topic TEXT
    )""")
    conn.executemany("INSERT INTO entries(tag,key,date,text,source) VALUES(?,?,?,?,?)", rows)

    manual_n = 0
    if os.path.exists(MANUAL):
        manual_rows = []
        for line in open(MANUAL, encoding="utf-8"):
            line = line.strip()
            if not line:
                continue
            try:
                o = json.loads(line)
            except Exception:
                continue
            if not (o.get("topic") or "").strip() or not (o.get("text") or "").strip():
                continue
            manual_rows.append((o.get("tag") or "原话", o.get("key") or o.get("topic"), o.get("date") or "",
                                o.get("text"), o.get("source") or "manual", o.get("topic")))
        conn.executemany("INSERT INTO entries(tag,key,date,text,source,topic) VALUES(?,?,?,?,?,?)", manual_rows)
        manual_n = len(manual_rows)

    for col in ("tag", "date", "key", "topic"):
        conn.execute(f"CREATE INDEX idx_entries_{col} ON entries({col})")
    conn.execute(NOTES_SCHEMA)
    conn.executemany(
        "INSERT OR REPLACE INTO notes(topic,aliases,anchor_id,anchor_key,now_text,next_text,dont_text,updated_at,source) VALUES(?,?,?,?,?,?,?,?,?)",
        old_notes,
    )
    # 备注锚点按原话内容重新对回新 entries
    for (topic, aid) in conn.execute("SELECT topic, anchor_id FROM notes WHERE anchor_id IS NOT NULL").fetchall():
        old = old_anchor_rows.get(aid)
        if not old:
            conn.execute("UPDATE notes SET anchor_id=NULL WHERE topic=? AND anchor_id=?", (topic, aid))
            continue
        tag, key, date, text, src = old
        nr = conn.execute(
            "SELECT id FROM entries WHERE tag=? AND key=? AND date IS ? AND text=? AND source=? ORDER BY id LIMIT 1",
            (tag, key, date, text, src),
        ).fetchone()
        if nr is None:
            conn.execute("UPDATE notes SET anchor_id=NULL WHERE topic=? AND anchor_id=?", (topic, aid))
        elif nr[0] != aid:
            conn.execute("UPDATE notes SET anchor_id=? WHERE topic=?", (nr[0], topic))

    if old_vec:
        conn.execute(VEC_SCHEMA)
        conn.executemany(
            "INSERT OR REPLACE INTO vec(id,model,dim,v,hash,updated_at) VALUES(?,?,?,?,?,?)", old_vec
        )
        conn.execute("DELETE FROM vec WHERE id NOT IN (SELECT id FROM entries)")
    # pending 待定区、recycle 回收表整表原样搬回（重建不能把待定/回收记录冲掉）
    for tbl, dump in (("pending", old_pending), ("recycle", old_recycle)):
        if not dump:
            continue
        conn.execute(dump["sql"])
        cols = dump["cols"]
        if cols and dump["rows"]:
            conn.executemany(
                "INSERT INTO %s(%s) VALUES(%s)" % (tbl, ",".join(cols), ",".join("?" * len(cols))),
                dump["rows"],
            )
    # score_adjust 手动加减分表搬回（按原话内容把 entry_id 对回新 id）
    if old_score_adjust:
        conn.execute("CREATE TABLE IF NOT EXISTS score_adjust("
                     "entry_id INTEGER PRIMARY KEY, delta REAL NOT NULL, note TEXT, updated_at TEXT)")
        for (old_eid, delta, note, upd, tag, key, date, text, src) in old_score_adjust:
            nr = conn.execute(
                "SELECT id FROM entries WHERE tag=? AND key=? AND date IS ? AND text=? AND source=? ORDER BY id LIMIT 1",
                (tag, key, date, text, src),
            ).fetchone()
            if nr is not None:
                conn.execute("INSERT OR REPLACE INTO score_adjust(entry_id,delta,note,updated_at) VALUES(?,?,?,?)",
                             (nr[0], delta, note, upd))
    conn.commit()

    # VACUUM INTO 临时文件再换回，兼容部分 Windows 环境
    TMP_OUT = OUT + ".vacuuming"
    if os.path.exists(TMP_OUT):
        os.remove(TMP_OUT)
    conn.execute("VACUUM INTO ?", (TMP_OUT,))
    conn.close()
    for _ in range(40):
        try:
            os.replace(TMP_OUT, OUT)
            break
        except PermissionError:
            time.sleep(0.25)
    else:
        raise SystemExit("换不回 vacuum 后的 mem.sqlite（被别的程序占着？）")

    conn = sqlite3.connect(OUT)
    n = conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
    by_tag = conn.execute("SELECT tag, COUNT(*) FROM entries GROUP BY tag ORDER BY COUNT(*) DESC").fetchall()
    vec_n = 0
    try:
        vec_n = conn.execute("SELECT COUNT(*) FROM vec").fetchone()[0]
    except Exception:
        pass

    def _count(tbl):
        try:
            return conn.execute("SELECT COUNT(*) FROM %s" % tbl).fetchone()[0]
        except Exception:
            return 0

    pending_n, recycle_n = _count("pending"), _count("recycle")
    adjust_n = _count("score_adjust")
    conn.close()
    out = dict(stats)
    out.update({"manual_entries": manual_n, "total_entries": n, "by_tag": by_tag,
                "notes": len(old_notes), "vec": vec_n, "pending": pending_n, "recycle": recycle_n,
                "score_adjust": adjust_n, "db_bytes": os.path.getsize(OUT)})
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
