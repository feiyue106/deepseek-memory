# -*- coding: utf-8 -*-
"""记忆系统 v1.3 手动加减分 / 改权重（记日志，可查）

用法:
  python adjust.py entry <entries.id> <+N|-N|set:N> [--why "说明"]
  python adjust.py category <类别> <+N|-N|set:N> [--why "说明"]
  python adjust.py list                    # 看目前有哪些条目被手动改过分
  python adjust.py log [--tail N]          # 看调整日志（默认最近 20 条）
  python adjust.py config                  # 看当前分数线、权重、自己补的词

说明:
  entry     对单条已入库条目手动加分/扣分（累加），或 set:N 把这条的手动修正直接定为 N（0 = 取消）。
            存在库里 score_adjust 表；search.py 排序时会算上这个修正并标出来。
  category  改某类内容的权重（配置在 score_config.json 的 weights 里，改完立即生效），
            set:N 直接设成 N。类别名见 score.py / README：date_time number commit preference
            relationship important_day daily_life mood_body important name work long_sentence。
  每次调整都追加一行到 adjust_log.jsonl：时间、对象、改前、改后、说明。
  用 --why 写一句为什么调，方便一周后复盘。
"""
import os
import sys
import json
import sqlite3
import datetime

sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "mem.sqlite")
LOG_FILE = os.path.join(HERE, "adjust_log.jsonl")
if HERE not in sys.path:
    sys.path.insert(0, HERE)
TZ = datetime.timezone(datetime.timedelta(hours=8))

SCHEMA = """CREATE TABLE IF NOT EXISTS score_adjust(
  entry_id INTEGER PRIMARY KEY,
  delta REAL NOT NULL,
  note TEXT,
  updated_at TEXT
)"""

VALID_CATEGORIES = ("date_time", "number", "commit", "preference", "relationship",
                    "important_day", "daily_life", "mood_body", "important", "name",
                    "work", "long_sentence")


def now_str():
    return datetime.datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S")


def ensure_table(conn):
    conn.execute(SCHEMA)


def connect():
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    ensure_table(conn)
    return conn


def parse_adjust(raw):
    """'+2' / '-1' / 'set:3' -> (mode, value)；mode 是 add 或 set。"""
    s = (raw or "").strip().replace(" ", "")
    if not s:
        raise ValueError("缺少数值，例：+2 / -1 / set:3")
    if s.lower().startswith("set:") or s.lower().startswith("set="):
        v = float(s.split(":", 1)[1] if ":" in s else s.split("=", 1)[1])
        return "set", (int(v) if v.is_integer() else v)
    v = float(s)
    return "add", (int(v) if v.is_integer() else v)


def append_log(rec):
    rec = dict(rec)
    rec.setdefault("at", now_str())
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def get_entry_delta(conn, eid):
    try:
        r = conn.execute("SELECT delta FROM score_adjust WHERE entry_id=?", (eid,)).fetchone()
        return float(r["delta"]) if r else 0.0
    except Exception:
        return 0.0


def adjust_entry(eid, raw, why="", conn=None):
    """对单条 entries 手动加分/扣分。返回 dict（改前/改后等）。"""
    own = conn is None
    if own:
        conn = connect()
    try:
        row = conn.execute("SELECT id, text, topic FROM entries WHERE id=?", (eid,)).fetchone()
        if not row:
            raise LookupError(f"entries 里没有 id={eid}")
        mode, val = parse_adjust(raw)
        before = get_entry_delta(conn, eid)
        after = (before + val) if mode == "add" else val
        after = int(after) if float(after).is_integer() else round(float(after), 4)
        if after == 0:
            conn.execute("DELETE FROM score_adjust WHERE entry_id=?", (eid,))
        else:
            conn.execute(
                "INSERT OR REPLACE INTO score_adjust(entry_id,delta,note,updated_at) VALUES(?,?,?,?)",
                (eid, after, why or "", now_str()),
            )
        conn.commit()
        out = {"scope": "entry", "entry_id": eid, "mode": mode, "value": val,
               "before": before, "after": after, "why": why or "",
               "text_preview": (row["text"] or "").replace("\n", " / ")[:60],
               "topic": row["topic"] or ""}
        append_log(dict(out, at=now_str()))
        return out
    finally:
        if own:
            conn.close()


def adjust_category(key, raw, why="", config=None):
    """改 score_config.json 里某一类的权重。返回 dict。"""
    import score as score_mod
    key = (key or "").strip()
    if key not in VALID_CATEGORIES:
        raise ValueError(f"不认识的类别: {key}（可用：{' '.join(VALID_CATEGORIES)}）")
    cfg = score_mod.load_config()
    before = cfg["weights"].get(key, 0)
    mode, val = parse_adjust(raw)
    after = (before + val) if mode == "add" else val
    after = int(after) if float(after).is_integer() else round(float(after), 4)
    cfg["weights"][key] = after
    p = score_mod.save_config(cfg, config)
    out = {"scope": "category", "target": key, "mode": mode, "value": val,
           "before": before, "after": after, "why": why or "", "config": os.path.basename(p)}
    append_log(dict(out, at=now_str()))
    return out


def read_log():
    rows = []
    if os.path.exists(LOG_FILE):
        for line in open(LOG_FILE, encoding="utf-8"):
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except Exception:
                continue
    return rows


def parse_why(args):
    why = ""
    if "--why" in args:
        i = args.index("--why")
        why = args[i + 1] if i + 1 < len(args) else ""
        del args[i:i + 2]
    return why, args


def fmt_num(v):
    v = float(v)
    return str(int(v)) if v.is_integer() else f"{v:g}"


def main():
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help", "help"):
        print(__doc__.strip())
        return
    cmd = args[0]
    rest = args[1:]
    if cmd == "entry":
        why, rest = parse_why(rest)
        if len(rest) < 2:
            raise SystemExit("用法: python adjust.py entry <entries.id> <+N|-N|set:N> [--why 说明]")
        try:
            out = adjust_entry(int(rest[0]), rest[1], why=why)
        except (LookupError, ValueError) as e:
            raise SystemExit(str(e))
        print(f"entries id={out['entry_id']} 手动修正：{fmt_num(out['before'])} -> {fmt_num(out['after'])}"
              f"（{out['mode']} {out['value']:+g}） · {out['text_preview']}")
        return
    if cmd == "category":
        why, rest = parse_why(rest)
        if len(rest) < 2:
            raise SystemExit("用法: python adjust.py category <类别> <+N|-N|set:N> [--why 说明]")
        try:
            out = adjust_category(rest[0], rest[1], why=why)
        except ValueError as e:
            raise SystemExit(str(e))
        print(f"类别 {out['target']} 权重：{fmt_num(out['before'])} -> {fmt_num(out['after'])}"
              f"（已写入 {out['config']}，立即生效）")
        return
    if cmd == "list":
        conn = connect()
        rows = conn.execute("SELECT * FROM score_adjust ORDER BY entry_id").fetchall()
        conn.close()
        if not rows:
            print("目前没有条目被手动加减分")
            return
        for r in rows:
            print(f"  entries id={r['entry_id']}  手动修正 {r['delta']:+g}  {r['note'] or ''}  ({r['updated_at']})")
        print(f"—— 共 {len(rows)} 条 ——")
        return
    if cmd == "log":
        tail = 20
        if "--tail" in rest:
            i = rest.index("--tail")
            tail = int(rest[i + 1])
        rows = read_log()
        if not rows:
            print("调整日志是空的")
            return
        for r in rows[-tail:]:
            if r.get("scope") == "entry":
                print(f"{r['at']}  条目 id={r.get('entry_id')}  {fmt_num(r.get('before', 0))} -> "
                      f"{fmt_num(r.get('after', 0))}  {r.get('why') or ''}  {r.get('text_preview') or ''}")
            elif r.get("scope") == "category":
                print(f"{r['at']}  类别 {r.get('target')}  {fmt_num(r.get('before', 0))} -> "
                      f"{fmt_num(r.get('after', 0))}  {r.get('why') or ''}")
            else:
                print(f"{r['at']}  {r.get('scope')}  {r.get('why') or ''}  {json.dumps(r, ensure_ascii=False)[:120]}")
        print(f"—— 共 {len(rows)} 条日志，显示最近 {min(tail, len(rows))} 条 ——")
        return
    if cmd == "config":
        import score as score_mod
        cfg = score_mod.load_config()
        print(f"配置文件：{score_mod.config_path()}")
        print(f"入库线 in_threshold = {cfg['in_threshold']}；待定线 pending_threshold = {cfg['pending_threshold']}")
        for k in VALID_CATEGORIES:
            print(f"  {k:14s} {score_mod.RULE_LABELS.get(k, k)} = {fmt_num(cfg['weights'].get(k, 0))}")
        extra = {k: v for k, v in (cfg.get("extra_words") or {}).items() if v}
        if extra:
            print("extra_words:", json.dumps(extra, ensure_ascii=False))
        return
    raise SystemExit(f"不认识的命令: {cmd}（可用 entry / category / list / log / config）")


if __name__ == "__main__":
    main()
