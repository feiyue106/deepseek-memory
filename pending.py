# -*- coding: utf-8 -*-
"""记忆系统 v1.2：待定区 + 回收表（不真删）

用法:
  python pending.py list                  # 看待定（含保质期、分数、命中规则）
  python pending.py list --all            # 连已入库/已丢弃的一起看
  python pending.py show <id>
  python pending.py admit <id> [--topic 主题] [--note 备注] [--next ...] [--dont ...] [--aliases ...]
  python pending.py drop <id> [--why "不记"]
  python pending.py sweep                 # 每晚存档扫一眼：过期待定 -> 已丢弃并挪进回收表；回收表到期 -> 标「已清」
  python pending.py recycle               # 看回收表（含已清）

规矩:
  - 待定有保质期 PENDING_TTL_DAYS=7 天，过期由 sweep 标「已丢弃」并挪进 recycle 表
  - 回收表里放 RECYCLE_KEEP_DAYS=14 天再「清」；清只是把 state 标成「已清」，行永远保留，不 DELETE
  - admit 才真正进 entries，走 add_entry 的门禁：必须 topic + note（note 可以先写 待补）
  - drop 的原话也进回收表，不直接从待定区蒸发
"""
import sqlite3
import os
import sys
import json
import datetime

sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "mem.sqlite")
TZ = datetime.timezone(datetime.timedelta(hours=8))

PENDING_TTL_DAYS = 7    # 待定保质期（天）
RECYCLE_KEEP_DAYS = 14  # 回收表里放多久再标「已清」（天）

PENDING_SCHEMA = """CREATE TABLE IF NOT EXISTS pending(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  created_at TEXT NOT NULL,
  date TEXT,
  text TEXT NOT NULL,
  topic TEXT,
  note TEXT,
  tag TEXT,
  key TEXT,
  next_text TEXT,
  dont_text TEXT,
  aliases TEXT,
  source TEXT,
  score REAL,
  reasons TEXT,
  status TEXT NOT NULL DEFAULT '待定',
  expires_at TEXT,
  decided_at TEXT,
  decided_by TEXT,
  entry_id INTEGER
)"""

RECYCLE_SCHEMA = """CREATE TABLE IF NOT EXISTS recycle(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  orig_table TEXT NOT NULL,
  orig_id INTEGER,
  kind TEXT NOT NULL,
  text TEXT,
  topic TEXT,
  payload TEXT,
  recycled_at TEXT NOT NULL,
  purge_after TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT '在回收表',
  cleared_at TEXT
)"""


def now_dt():
    return datetime.datetime.now(TZ).replace(microsecond=0)


def fmt_dt(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def now_str():
    return fmt_dt(now_dt())


def today_str():
    return now_dt().strftime("%Y-%m-%d")


def parse_dt(s):
    if not s:
        return None
    for f in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.datetime.strptime(s, f).replace(tzinfo=TZ)
        except ValueError:
            continue
    return None


def ensure_schema(conn):
    conn.execute(PENDING_SCHEMA)
    conn.execute(RECYCLE_SCHEMA)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(pending)").fetchall()]
    if "entry_id" not in cols:
        conn.execute("ALTER TABLE pending ADD COLUMN entry_id INTEGER")


def connect():
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    ensure_schema(conn)
    return conn


def add_pending(text, result=None, topic=None, note=None, tag="原话", key=None, date=None,
                next_text=None, dont_text=None, aliases=None, source="add_entry.py",
                ttl_days=PENDING_TTL_DAYS, conn=None):
    """把一条拿不准的原话记进待定区，返回 (pending_id, expires_at)。"""
    own = conn is None
    if own:
        conn = connect()
    try:
        created = now_dt()
        expires = created + datetime.timedelta(days=ttl_days)
        score_val = float(result.get("score", 0)) if result else 0.0
        reasons = json.dumps(result.get("reasons", []) if result else [], ensure_ascii=False)
        cur = conn.execute(
            """INSERT INTO pending(created_at,date,text,topic,note,tag,key,next_text,dont_text,aliases,
                                   source,score,reasons,status,expires_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (fmt_dt(created), date or today_str(), text, topic or "", note or "", tag or "原话",
             key or topic or "", next_text or "", dont_text or "", aliases or "",
             source or "add_entry.py", score_val, reasons, "待定", fmt_dt(expires)),
        )
        conn.commit()
        return cur.lastrowid, fmt_dt(expires)
    finally:
        if own:
            conn.close()


def _row_to_payload(row):
    return json.dumps({k: row[k] for k in row.keys()}, ensure_ascii=False)


def _recycle(conn, row, kind, recycled_dt, why_by=""):
    payload = _row_to_payload(row)
    if why_by:
        try:
            d = json.loads(payload)
            d["kind_note"] = why_by
            payload = json.dumps(d, ensure_ascii=False)
        except Exception:
            pass
    purge = recycled_dt + datetime.timedelta(days=RECYCLE_KEEP_DAYS)
    cur = conn.execute(
        """INSERT INTO recycle(orig_table,orig_id,kind,text,topic,payload,recycled_at,purge_after,state)
           VALUES(?,?,?,?,?,?,?,?,?)""",
        ("pending", row["id"], kind, row["text"], row["topic"] or "", payload,
         fmt_dt(recycled_dt), fmt_dt(purge), "在回收表"),
    )
    return cur.lastrowid


def list_pending(all_rows=False, conn=None):
    own = conn is None
    if own:
        conn = connect()
    try:
        if all_rows:
            return [dict(r) for r in conn.execute("SELECT * FROM pending ORDER BY id DESC").fetchall()]
        return [dict(r) for r in conn.execute(
            "SELECT * FROM pending WHERE status='待定' ORDER BY id").fetchall()]
    finally:
        if own:
            conn.close()


def get_pending(pid, conn=None):
    own = conn is None
    if own:
        conn = connect()
    try:
        r = conn.execute("SELECT * FROM pending WHERE id=?", (pid,)).fetchone()
        return dict(r) if r else None
    finally:
        if own:
            conn.close()


def drop(pid, why="", by="user", conn=None):
    """标记已丢弃并挪进回收表（不真删）。返回 (ok, msg)。"""
    own = conn is None
    if own:
        conn = connect()
    try:
        row = conn.execute("SELECT * FROM pending WHERE id=?", (pid,)).fetchone()
        if not row:
            return False, f"pending 里没有 id={pid}"
        if row["status"] != "待定":
            return False, f"pending id={pid} 现在是「{row['status']}」，不是待定"
        now = now_dt()
        conn.execute(
            "UPDATE pending SET status='已丢弃', decided_at=?, decided_by=? WHERE id=?",
            (fmt_dt(now), by or "user", pid),
        )
        rid = _recycle(conn, row, "已丢弃", now, why or "")
        conn.commit()
        return True, f"pending id={pid} 已丢弃 -> recycle id={rid}（放 {RECYCLE_KEEP_DAYS} 天再标已清，不真删）"
    finally:
        if own:
            conn.close()


def admit(pid, topic=None, note=None, next_text=None, dont_text=None, aliases=None,
          by="user", conn=None):
    """待定转正：走 add_entry 门禁写进 entries。返回 (ok, msg, entry_id)。"""
    own = conn is None
    if own:
        conn = connect()
    try:
        row = conn.execute("SELECT * FROM pending WHERE id=?", (pid,)).fetchone()
        if not row:
            return False, f"pending 里没有 id={pid}", None
        if row["status"] != "待定":
            return False, f"pending id={pid} 现在是「{row['status']}」，不是待定", None
        topic = (topic if topic is not None else row["topic"] or "").strip()
        note = (note if note is not None else row["note"] or "").strip()
        if not topic:
            return False, "缺 topic：admit 时要带 --topic（或原待定里已有）", None
        if not note:
            return False, "缺 note：admit 时要带 --note（可以先写 待补）", None
        if own:
            conn.close()
            own = False
        import add_entry as add_entry_mod
        res = add_entry_mod.add_entry(
            topic=topic, text=row["text"], note=note, tag=row["tag"] or "原话",
            key=row["key"] or topic, date=row["date"], next_text=next_text,
            dont_text=dont_text, aliases=aliases, source=row["source"] or "manual",
            force=True,
        )
        eid = res.get("id")
        conn2 = connect()
        try:
            now = now_dt()
            conn2.execute(
                "UPDATE pending SET status='已入库', decided_at=?, decided_by=?, entry_id=?, "
                "topic=?, note=? WHERE id=?",
                (fmt_dt(now), by or "user", eid, topic, note, pid),
            )
            conn2.commit()
        finally:
            conn2.close()
        return True, f"pending id={pid} 已转正 -> entries id={eid} · 主题【{topic}】", eid
    finally:
        if own:
            try:
                conn.close()
            except Exception:
                pass


def sweep(now=None, conn=None):
    """每晚存档扫一眼：过期待定 -> 已丢弃+回收表；回收表到期 -> 标已清（不删）。"""
    own = conn is None
    if own:
        conn = connect()
    try:
        now = now or now_dt()
        n_expired = 0
        for row in conn.execute("SELECT * FROM pending WHERE status='待定' AND expires_at<=? ORDER BY id",
                                (fmt_dt(now),)).fetchall():
            conn.execute(
                "UPDATE pending SET status='已丢弃', decided_at=?, decided_by='expiry' WHERE id=?",
                (fmt_dt(now), row["id"]),
            )
            _recycle(conn, row, "已丢弃", now, "待定保质期到了（自动）")
            n_expired += 1
        n_cleared = 0
        for row in conn.execute("SELECT id FROM recycle WHERE state='在回收表' AND purge_after<=?",
                                (fmt_dt(now),)).fetchall():
            conn.execute("UPDATE recycle SET state='已清', cleared_at=? WHERE id=?",
                         (fmt_dt(now), row["id"]))
            n_cleared += 1
        conn.commit()
        return {"expired_to_recycle": n_expired, "cleared": n_cleared,
                "pending_left": conn.execute("SELECT COUNT(*) FROM pending WHERE status='待定'").fetchone()[0],
                "recycle_rows": conn.execute("SELECT COUNT(*) FROM recycle").fetchone()[0]}
    finally:
        if own:
            conn.close()


def format_reasons(raw):
    try:
        arr = json.loads(raw or "[]")
    except Exception:
        return raw or "—"
    parts = []
    for x in arr:
        extra = ("=" + x["hit"]) if x.get("hit") else ""
        label = x.get("label") or x.get("rule") or "?"
        d = x.get("delta", 0)
        try:
            dtxt = f"{int(d):+d}" if float(d).is_integer() else f"{float(d):+g}"
        except Exception:
            dtxt = str(d)
        parts.append(f"{label}{extra} {dtxt}")
    return " ; ".join(parts) if parts else "—"


def format_pending(row):
    lines = [f"〔待定 #{row['id']}〕{row['status']} · {row['score']:.0f}分 · 记于 {row['created_at']} · "
             f"保质期到 {row['expires_at']}"]
    lines.append(f"  主题：{row['topic'] or '—'}    备注：{row['note'] or '—'}")
    lines.append(f"  原话：{(row['text'] or '').replace(chr(10), ' / ')}")
    lines.append(f"  命中：{format_reasons(row.get('reasons'))}")
    if row.get("decided_at"):
        lines.append(f"  处理：{row['status']} · {row['decided_at']} · by {row.get('decided_by') or '—'}"
                     + (f" · entries id={row['entry_id']}" if row.get("entry_id") else ""))
    return "\n".join(lines)


def print_recycle(conn, limit=50):
    rows = conn.execute("SELECT * FROM recycle ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    total = conn.execute("SELECT COUNT(*) FROM recycle").fetchone()[0]
    if not rows:
        print("回收表是空的")
        return
    for r in rows:
        d = dict(r)
        txt = (d["text"] or "").replace("\n", " / ")[:70]
        print(f"〔回收 #{d['id']}〕{d['kind']} · {d['state']} · 来自 {d['orig_table']}#{d['orig_id']} · "
              f"主题【{d['topic'] or '—'}】")
        print(f"  原话：{txt}")
        print(f"  回收于 {d['recycled_at']} · {d['purge_after']} 后可标已清"
              + (f" · 已清于 {d['cleared_at']}" if d.get("cleared_at") else ""))
    print(f"—— 回收表共 {total} 条（不真删；显示最近 {len(rows)} 条）——")


def main():
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help", "help"):
        print(__doc__.strip())
        return
    cmd = args[0]
    rest = args[1:]
    if cmd == "list":
        conn = connect()
        rows = list_pending(all_rows="--all" in rest, conn=conn)
        conn.close()
        if not rows:
            print("待定区是空的")
            return
        for r in rows:
            print(format_pending(r))
        print(f"—— 共 {len(rows)} 条 ——")
        return
    if cmd == "recycle":
        conn = connect()
        print_recycle(conn)
        conn.close()
        return
    if cmd == "show":
        if not rest:
            raise SystemExit("用法: python pending.py show <id>")
        row = get_pending(int(rest[0]))
        if not row:
            raise SystemExit(f"pending 里没有 id={rest[0]}")
        print(format_pending(row))
        return
    if cmd == "drop":
        if not rest:
            raise SystemExit("用法: python pending.py drop <id> [--why ...]")
        why = ""
        if "--why" in rest:
            i = rest.index("--why")
            why = rest[i + 1] if i + 1 < len(rest) else ""
        ok, msg = drop(int(rest[0]), why=why)
        print(msg)
        if not ok:
            raise SystemExit(1)
        return
    if cmd == "admit":
        if not rest:
            raise SystemExit("用法: python pending.py admit <id> [--topic ...] [--note ...]")
        opts = {"topic": None, "note": None, "next": None, "dont": None, "aliases": None}
        i = 1
        while i < len(rest):
            a = rest[i]
            if not a.startswith("--") or a[2:] not in opts or i + 1 >= len(rest):
                raise SystemExit(f"看不懂参数: {a}")
            opts[a[2:]] = rest[i + 1]
            i += 2
        ok, msg, _ = admit(int(rest[0]), topic=opts["topic"], note=opts["note"],
                           next_text=opts["next"], dont_text=opts["dont"], aliases=opts["aliases"])
        print(msg)
        if not ok:
            raise SystemExit(1)
        return
    if cmd == "sweep":
        st = sweep()
        print(f"sweep：过期待定转回收 {st['expired_to_recycle']} 条；回收表到期标已清 {st['cleared']} 条"
              f"（数据保留，不删）；待定还剩 {st['pending_left']} 条，回收表共 {st['recycle_rows']} 条")
        return
    raise SystemExit(f"不认识的命令: {cmd}（可用 list / show / admit / drop / sweep / recycle）")


if __name__ == "__main__":
    main()
