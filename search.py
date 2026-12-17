# -*- coding: utf-8 -*-
"""记忆数据库检索：python search.py 关键词 [关键词2 ...] [-n 条数] [--no-vec] [--vec-n 条数] [--vec-min 相似度]
v1.2-alpha：命中主题时先显示该主题最新备注（现在到哪 / 下一步 / 别动），
同一主题的旧原话沉底，只留一行「旧原话，见主条 <topic>」，最新那条当正文。
v1.2-alpha + 本地向量联想：关键词结果照旧排前面，后面追加「联想」段（vec 表，bge-m3，默认 top5、相似度≥0.45）。
嵌入服务不可用/没算向量时联想段安静跳过，关键词结果照常给。--no-vec 关联想。
v1.2 虚词过滤：为什么/怎么/是不是/那种感觉… 这类虚词先滤掉再查；只剩虚词时用上一条查过的实词兜底
（关键词 + 向量都按上一条的实词来），上一条存在 .last_search.json。
v1.3 手动加减分：关键词排序时算上 score_adjust 表里对该条目的手动修正（adjust.py entry），
命中行会标「手动修正 +N」。
"""
import sqlite3, os, sys, re, json

sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "mem.sqlite")
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import notes as notes_mod

VEC_MODEL = "bge-m3"  # 和 embed.py 的 MODEL 保持一致
VEC_TOP = 5      # 联想最多几条
VEC_MIN = 0.45   # 余弦相似度门槛（实测调的）

# ---------- v1.2 虚词过滤 ----------
STOPWORDS = [
    "为什么", "为啥", "为何", "怎么回事", "怎么办", "怎么样", "怎么", "怎样", "咋办", "咋样", "咋",
    "是不是", "是否", "能不能", "能否", "可不可以", "可以吗", "会不会", "有没有", "要不要",
    "对不对", "好不好", "行不行", "那种感觉", "这种感觉", "什么感觉", "那感觉", "这感觉",
    "什么", "啥", "如何", "请问", "问一下", "想知道", "告诉我", "那个", "这个", "那些", "这些",
    "那种", "这种", "感觉", "好像", "一下", "一点", "一些", "到底", "究竟", "然后", "所以",
    "但是", "就是", "其实", "还是", "或者",
]
STOPWORDS_SORTED = sorted(STOPWORDS, key=len, reverse=True)
PARTICLES = "的了吗呢啊吧呀嘛哦哈嗯诶哇啦咯呗"
PUNCT_RE = re.compile(r"[，。！？、,.!?~～…·\"'“”‘’()（）\[\]【】<>《》:：;；\-]+")
LAST_QUERY_FILE = os.path.join(HERE, ".last_search.json")


def clean_token(tok):
    """把一条参数里的虚词和句尾语气词剥掉，剩下实词；返回 (实词, 剥掉的虚词列表)。"""
    s = PUNCT_RE.sub("", (tok or "").strip().lower())
    removed = []
    if not s:
        return "", []
    for w in STOPWORDS_SORTED:
        if w and w in s:
            s = s.replace(w, "")
            removed.append(w)
    while len(s) > 1 and s[0] in PARTICLES:
        s = s[1:]
    while len(s) > 1 and s[-1] in PARTICLES:
        s = s[:-1]
    if not s or (len(s) == 1 and s in PARTICLES):
        return "", []
    return s, removed


def filter_tokens(raw_tokens):
    """返回 (kept, dropped)。一条参数里有空格就拆开分别滤。"""
    kept, dropped = [], []
    for raw in raw_tokens:
        for part in re.split(r"\s+", (raw or "").strip()):
            if not part:
                continue
            c, removed = clean_token(part)
            if c:
                if c not in kept:
                    kept.append(c)
                for w in removed:
                    if w not in dropped:
                        dropped.append(w)
            else:
                if part not in dropped:
                    dropped.append(part)
    return kept, dropped


def load_last_query():
    try:
        with open(LAST_QUERY_FILE, encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict) and d.get("tokens"):
            return d
    except Exception:
        pass
    return None


def save_last_query(raw_tokens, kept):
    try:
        import datetime
        d = {"raw": " ".join(raw_tokens), "tokens": kept,
             "at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
        tmp = LAST_QUERY_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
        os.replace(tmp, LAST_QUERY_FILE)
    except Exception:
        pass


def vec_recall(query_text, exclude_ids=(), top_n=VEC_TOP, min_sim=VEC_MIN):
    """本地向量联想：查 query 的 embedding，和 vec 表比余弦。任何异常都返回 []（安静降级）。"""
    try:
        import numpy as np
        import embed as embed_mod
        model = embed_mod.MODEL
        dim = embed_mod.DIM
        conn = sqlite3.connect(DB)
        rows = conn.execute(
            "SELECT id, v FROM vec WHERE model=? AND dim=? AND length(v)=?",
            (model, dim, dim * 4),
        ).fetchall()
        conn.close()
        if not rows:
            return []
        q = embed_mod.embed_one(query_text, model=model)
        if q is None or len(q) != dim:
            return []
        mat = np.frombuffer(b"".join(r[1] for r in rows), dtype=np.float32).reshape(len(rows), dim)
        sims = mat @ q.astype(np.float32)
        order = np.argsort(-sims)
        out = []
        for i in order:
            if len(out) >= top_n:
                break
            s = float(sims[int(i)])
            if s < min_sim:
                break
            eid = rows[int(i)][0]
            if eid in exclude_ids:
                continue
            out.append((s, eid))
        return out
    except Exception:
        return []


def row_topic(r):
    try:
        return r["topic"] if "topic" in r.keys() else None
    except Exception:
        return None


def missing_flag_for_row(r, notes_by_topic):
    """条目带 topic、但该主题没备注或备注还是「待补」-> 标 [缺备注]"""
    topic = row_topic(r)
    if not topic:
        return ""
    if notes_mod.note_missing(notes_by_topic.get(topic)):
        return "  [缺备注]"
    return ""


def load_adjust_map():
    """v1.3：读 score_adjust 表（entry_id -> 手动修正值）。表不存在/读失败返回 {}。"""
    try:
        conn = sqlite3.connect(DB)
        rows = conn.execute("SELECT entry_id, delta FROM score_adjust").fetchall()
        conn.close()
        return {int(a): float(b) for a, b in rows}
    except Exception:
        return {}


def fmt_adj(v):
    v = float(v)
    return f"{int(v):+d}" if v.is_integer() else f"{v:+g}"


def excerpt(text, term, radius=70):
    i = text.lower().find(term.lower())
    if i < 0:
        return text[:radius * 2].replace("\n", " / ")
    a = max(0, i - radius)
    b = min(len(text), i + len(term) + radius)
    return ("…" if a > 0 else "") + text[a:b].replace("\n", " / ") + ("…" if b < len(text) else "")


def search(tokens, limit=8):
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    # 先粗筛：任一 token 出现在 key/text/tag 里
    where = " OR ".join("(key LIKE ? OR text LIKE ? OR tag LIKE ? OR date LIKE ?)" for _ in tokens)
    params = []
    for t in tokens:
        params += [f"%{t}%"] * 4
    rows = conn.execute(f"SELECT * FROM entries WHERE {where}", params).fetchall()
    adjust_map = load_adjust_map()
    scored = []
    for r in rows:
        text = r["text"] or ""
        key = r["key"] or ""
        tag = r["tag"] or ""
        score = 0
        hit_all = True
        for t in tokens:
            tl = t.lower()
            c_text = text.lower().count(tl)
            c_key = key.lower().count(tl)
            c_tag = tag.lower().count(tl)
            if c_text + c_key + c_tag == 0:
                hit_all = False
            score += min(c_text, 8) + c_key * 6 + c_tag * 3
        if not hit_all:
            score *= 0.25  # 缺词的降权
        # 短条目、记忆卡略优先，避免长聊天段霸榜
        score += min(len(text), 1500) / 1500.0 * 0.6
        if tag in ("记忆", "画像", "约定", "主人", "事件", "技术", "想法", "摘要"):
            score += 1.2
        score += adjust_map.get(r["id"], 0.0)  # v1.3 手动加减分
        scored.append((score, r))
    scored.sort(key=lambda x: -x[0])
    conn.close()
    return scored[:limit]


def catalog(days=10):
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    dates = conn.execute(
        "SELECT date, COUNT(*) c FROM entries WHERE date<>'' GROUP BY date ORDER BY date DESC"
    ).fetchall()
    print("用法: python search.py 关键词 [关键词2] [-n 条数] | -d 日期 | -l 天数")
    print("—— 按天目录（先看这里挑词）——")
    for d in dates[:days]:
        rows = conn.execute(
            "SELECT tag, COUNT(*) c FROM entries WHERE date=? GROUP BY tag ORDER BY c DESC LIMIT 6",
            (d["date"],),
        ).fetchall()
        tags = " · ".join(f"{r['tag']}×{r['c']}" for r in rows)
        print(f"{d['date']} ({d['c']}条): {tags}")
    conn.close()


def day_list(date, limit=60):
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT * FROM entries WHERE date=? ORDER BY id LIMIT ?", (date, limit)
    ).fetchall()
    total = conn.execute("SELECT COUNT(*) FROM entries WHERE date=?", (date,)).fetchone()[0]
    conn.close()
    if not rows:
        print(f"{date} 没有条目")
        return
    for r in rows:
        text = (r["text"] or "").replace("\n", " / ")
        print(f"[{r['tag']}] {r['key']}: {text[:90]}")
    print(f"—— {date} 共 {total} 条，显示 {len(rows)} 条 ——")


def main():
    args = sys.argv[1:]
    limit = 8
    no_vec = "--no-vec" in args
    args = [a for a in args if a != "--no-vec"]
    vec_top = VEC_TOP
    if "--vec-n" in args:
        i = args.index("--vec-n")
        vec_top = int(args[i + 1])
        del args[i:i + 2]
    vec_min = VEC_MIN
    if "--vec-min" in args:
        i = args.index("--vec-min")
        vec_min = float(args[i + 1])
        del args[i:i + 2]
    if "-n" in args:
        i = args.index("-n")
        limit = int(args[i + 1])
        del args[i:i + 2]
    if "-d" in args:
        i = args.index("-d")
        date = args[i + 1]
        del args[i:i + 2]
        day_list(date)
        return
    if "-l" in args:
        i = args.index("-l")
        days = int(args[i + 1])
        del args[i:i + 2]
        catalog(days)
        return
    raw_tokens = [a for a in args if a.strip()]
    if not raw_tokens:
        catalog(10)
        return
    tokens, dropped = filter_tokens(raw_tokens)
    fallback_from = None
    if not tokens:
        last = load_last_query()
        if last and last.get("tokens"):
            tokens = last["tokens"]
            fallback_from = last.get("raw") or " ".join(tokens)
            print(f"—— 「{' '.join(raw_tokens)}」都是虚词，用上一条查的「{fallback_from}」兜底 ——")
        else:
            print("—— 只有虚词，没实词可查；也没有上一条可兜底，换个具体的词 ——")
            return
    else:
        if dropped:
            print(f"—— 已忽略虚词：{'、'.join(dropped)} ——")
        save_last_query(raw_tokens, tokens)
    res = search(tokens, limit)
    adjust_map = load_adjust_map()
    rows = [r for _, r in res]
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    all_notes = notes_mod.load_notes(conn)
    notes_by_topic = {n["topic"]: n for n in all_notes}
    direct = [n for n in all_notes if notes_mod.note_direct(n, tokens)]
    # 主题名没点到、但命中的原话条目里提到该主题别名的，也把备注带出来（有直接命中时就不混进来）
    indirect = [] if direct else [n for n in all_notes if notes_mod.note_matches(n, tokens, rows)]
    hit_notes = direct + indirect
    # 每个命中主题的「主条」：只有 explicit 锚点(anchor_id) 才在库里指一条主条原话；
    # 锚原话是文字(anchor_key)或待补充的，库里的条目一律算旧原话沉底。
    main_row = {}
    for n in hit_notes:
        if n.get("anchor_id"):
            ar = conn.execute("SELECT * FROM entries WHERE id=?", (n["anchor_id"],)).fetchone()
            if ar is not None and notes_mod.row_belongs(n, ar):
                main_row[n["topic"]] = ar
    # 联想召回（先算；服务不可用就返回空，安静跳过）
    vec_hits = []
    if not no_vec and vec_top > 0:
        exclude = set(r["id"] for r in rows) | set(a["id"] for a in main_row.values())
        vec_hits = vec_recall(" ".join(tokens), exclude, vec_top * 3, vec_min)
    if not res and not hit_notes and not vec_hits:
        conn.close()
        print("没找到相关条目")
        return
    for n in hit_notes:
        print(notes_mod.format_note(n))
        anchor = main_row.get(n["topic"])
        if anchor is not None and not any(anchor["id"] == r["id"] for r in rows):
            print(f"[{anchor['date'] or '—'}] ({anchor['tag']}) {anchor['key']}  ★主条·{n['topic']}")
            print("  " + excerpt(anchor["text"] or "", tokens[0]))
            print(f"  source={anchor['source']} id={anchor['id']}")
    if hit_notes:
        print()
    for score, r in res:
        adj_txt = f"  手动修正 {fmt_adj(adjust_map[r['id']])}" if r["id"] in adjust_map else ""
        # 一条原话提到多个主题时，优先归给关键词直接点到的那个主题
        owners = [n for n in hit_notes if notes_mod.row_belongs(n, r)]
        owners.sort(key=lambda n: 0 if notes_mod.note_direct(n, tokens) else 1)
        owner = owners[0] if owners else None
        if owner is not None:
            main = main_row.get(owner["topic"])
            if main is not None and main["id"] != r["id"]:
                print(f"[{r['date'] or '—'}] ({r['tag']}) {r['key']} —— 旧原话，见主条「{owner['topic']}」(id={main['id']})")
                continue
            if main is not None and main["id"] == r["id"]:
                print(f"[{r['date'] or '—'}] ({r['tag']}) {r['key']}  ★主条·{owner['topic']}")
                print("  " + excerpt(r["text"] or "", tokens[0]))
                print(f"  source={r['source']} id={r['id']} score={score:.1f}{adj_txt}")
                continue
            # 没有库内锚点：最新原话在上面备注里（文字或待补充），条目都是旧原话
            hint = "原话见上方备注" if owner.get("anchor_key") else "最新原话待补充"
            print(f"[{r['date'] or '—'}] ({r['tag']}) {r['key']} —— 旧原话，见主条「{owner['topic']}」({hint})")
            continue
        print(f"[{r['date'] or '—'}] ({r['tag']}) {r['key']}{missing_flag_for_row(r, notes_by_topic)}")
        print("  " + excerpt(r["text"] or "", tokens[0]))
        print(f"  source={r['source']} id={r['id']} score={score:.1f}{adj_txt}")

    # ---------- v1.2-alpha 联想召回段 ----------
    if vec_hits:
        hit_topics = set(n["topic"] for n in hit_notes)
        vrows = []
        for sim, vid in vec_hits:
            vr = conn.execute("SELECT * FROM entries WHERE id=?", (vid,)).fetchone()
            if vr is None:
                continue
            # 关键词已经点到的主题，联想不再重复带出它家的旧原话
            owners_all = [n for n in all_notes if notes_mod.row_belongs(n, vr)]
            if any(n["topic"] in hit_topics for n in owners_all):
                continue
            vrows.append((sim, vr, owners_all))
            if len(vrows) >= vec_top:
                break
        if vrows:
            printed_topics = set(hit_topics)
            owners_of = {}
            extra_notes = []
            for sim, vr, owners in vrows:
                if owners:
                    owners_of[vr["id"]] = owners[0]
                    for n in owners:
                        if n["topic"] not in printed_topics:
                            printed_topics.add(n["topic"])
                            extra_notes.append(n)
                            if n.get("anchor_id"):
                                ar = conn.execute("SELECT * FROM entries WHERE id=?", (n["anchor_id"],)).fetchone()
                                if ar is not None and notes_mod.row_belongs(n, ar):
                                    main_row[n["topic"]] = ar
            # 联想命中的原话属于还没出过备注的主题：把该主题最新的备注三格带出来
            if extra_notes:
                print()
                for n in extra_notes:
                    print(notes_mod.format_note(n))
                    anchor = main_row.get(n["topic"])
                    if (anchor is not None
                            and not any(anchor["id"] == x["id"] for x in rows)
                            and not any(anchor["id"] == x["id"] for _, x, _ in vrows)):
                        print(f"[{anchor['date'] or '—'}] ({anchor['tag']}) {anchor['key']}  ★主条·{n['topic']}")
                        print("  " + excerpt(anchor["text"] or "", tokens[0]))
                        print(f"  source={anchor['source']} id={anchor['id']}  〔联想带出〕")
            print()
            print(f"—— 联想（本地向量 {VEC_MODEL} · 相似度≥{vec_min:.2f} · 最多 {vec_top} 条，关键词已命中的不重复）——")
            for sim, vr, _ in vrows:
                owner = owners_of.get(vr["id"])
                if owner is not None:
                    main = main_row.get(owner["topic"])
                    if main is not None and main["id"] != vr["id"]:
                        print(f"[{vr['date'] or '—'}] ({vr['tag']}) {vr['key']}  [联想 {sim:.2f}] —— 旧原话，见主条「{owner['topic']}」(id={main['id']})")
                        continue
                    if main is not None and main["id"] == vr["id"]:
                        print(f"[{vr['date'] or '—'}] ({vr['tag']}) {vr['key']}  [联想 {sim:.2f}] ★主条·{owner['topic']}")
                        print("  " + excerpt(vr["text"] or "", tokens[0]))
                        print(f"  source={vr['source']} id={vr['id']} 联想相似度={sim:.2f}")
                        continue
                    hint = "原话见上方备注" if owner.get("anchor_key") else "最新原话待补充"
                    print(f"[{vr['date'] or '—'}] ({vr['tag']}) {vr['key']}  [联想 {sim:.2f}] —— 旧原话，见主条「{owner['topic']}」({hint})")
                    continue
                print(f"[{vr['date'] or '—'}] ({vr['tag']}) {vr['key']}  [联想 {sim:.2f}]{missing_flag_for_row(vr, notes_by_topic)}")
                print("  " + excerpt(vr["text"] or "", tokens[0]))
                print(f"  source={vr['source']} id={vr['id']} 联想相似度={sim:.2f}")
    conn.close()


if __name__ == "__main__":
    main()
