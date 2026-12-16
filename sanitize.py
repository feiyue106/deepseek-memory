# -*- coding: utf-8 -*-
"""把私有记忆库导出成脱敏后的 JSONL（用于分享/公开示例）

用法:
  python sanitize.py --db mem.sqlite --out sample.jsonl [--map maps.json]

脱敏规则（可叠加）:
  - 5~12 位连续数字（QQ 号/手机号等）-> [数字]
  - Windows 绝对路径 C:\\... / D:\\... -> [路径]
  - http(s) 链接 -> [链接]
  - 邮箱 -> [邮箱]
  - @某人 -> @[人]
  - maps.json 里的自定义替换，如 {"张三": "A", "某个昵称": "B"}（按最长优先替换）

输出每行: {"table":"entries"|"notes", ...字段}
数据库本身不会被修改。
"""
import argparse, json, os, re, sqlite3, sys

sys.stdout.reconfigure(encoding="utf-8")

RE_QQ = re.compile(r"(?<!\d)\d{5,12}(?!\d)")
RE_PATH = re.compile(r"[A-Za-z]:\\[^\s，。；;）)\]】\"']+")
RE_URL = re.compile(r"https?://[^\s，。；;）)\]】\"']+")
RE_MAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
RE_AT = re.compile(r"@(?!\[)[^\s，。；;:：]+")


def make_cleaner(mapping):
    pairs = sorted(mapping.items(), key=lambda kv: -len(kv[0])) if mapping else []

    def clean(s):
        if s is None:
            return None
        if not isinstance(s, str):
            return s
        for k, v in pairs:
            s = s.replace(k, v)
        s = RE_MAIL.sub("[邮箱]", s)
        s = RE_URL.sub("[链接]", s)
        s = RE_PATH.sub("[路径]", s)
        s = RE_AT.sub("@[人]", s)
        s = RE_QQ.sub("[数字]", s)
        return s
    return clean


def main():
    ap = argparse.ArgumentParser(description="导出脱敏后的记忆库 JSONL")
    ap.add_argument("--db", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "mem.sqlite"))
    ap.add_argument("--out", required=True)
    ap.add_argument("--map", default="", help="自定义替换表 JSON（可选）")
    a = ap.parse_args()

    mapping = {}
    if a.map and os.path.exists(a.map):
        mapping = json.load(open(a.map, encoding="utf-8"))
    clean = make_cleaner(mapping)

    conn = sqlite3.connect(a.db)
    conn.row_factory = sqlite3.Row
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
    n = 0
    with open(a.out, "w", encoding="utf-8") as f:
        if "entries" in tables:
            for r in conn.execute("SELECT * FROM entries ORDER BY id"):
                o = {k: clean(r[k]) for k in r.keys()}
                o["table"] = "entries"
                f.write(json.dumps(o, ensure_ascii=False) + "\n")
                n += 1
        if "notes" in tables:
            for r in conn.execute("SELECT * FROM notes ORDER BY topic"):
                o = {k: clean(r[k]) for k in r.keys()}
                o["table"] = "notes"
                f.write(json.dumps(o, ensure_ascii=False) + "\n")
                n += 1
    conn.close()
    print(f"已导出 {n} 行 -> {a.out}")


if __name__ == "__main__":
    main()
