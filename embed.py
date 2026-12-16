# -*- coding: utf-8 -*-
"""记忆系统：本地向量联想（给 entries 算 embedding 存 vec 表）

用法:
  python embed.py            # 增量：已有且 text 没变的跳过
  python embed.py --full     # 全部重算
  python embed.py --stats    # 只看 vec 表现状

嵌入服务：任何 OpenAI 兼容的 /v1/embeddings 接口（本地优先）。
配置方式（任选其一）:
  环境变量  MEMORY_EMBED_URL   完整接口地址，如 http://127.0.0.1:18765/v1/embeddings
            MEMORY_EMBED_TOKEN 可选 Bearer token
            MEMORY_EMBED_MODEL 默认 bge-m3
            MEMORY_EMBED_DIM   默认 1024
  或同目录 embedding-service.json:
            {"url": "...", "token": "...", "model": "bge-m3", "dim": 1024}
            （也兼容 {"port": 18765, "token": "..."}，拼成 http://127.0.0.1:<port>/v1/embeddings）
服务不可用时 search.py 会安静跳过联想段，关键词检索照常工作。
"""
import json, os, sys, sqlite3, time, hashlib, datetime

sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "mem.sqlite")
CFG_FILE = os.path.join(HERE, "embedding-service.json")

MODEL = os.environ.get("MEMORY_EMBED_MODEL", "bge-m3")
DIM = int(os.environ.get("MEMORY_EMBED_DIM", "1024"))
BATCH = 32
TIMEOUT = 180
TZ = datetime.timezone(datetime.timedelta(hours=8))

VEC_SCHEMA = """CREATE TABLE IF NOT EXISTS vec(
  id INTEGER PRIMARY KEY,
  model TEXT NOT NULL,
  dim INTEGER NOT NULL,
  v BLOB NOT NULL,
  hash TEXT,
  updated_at TEXT
)"""


def now_str():
    return datetime.datetime.now(TZ).strftime("%Y-%m-%d %H:%M")


def load_cfg():
    url = os.environ.get("MEMORY_EMBED_URL")
    token = os.environ.get("MEMORY_EMBED_TOKEN", "")
    if url:
        return url, token
    if os.path.exists(CFG_FILE):
        with open(CFG_FILE, encoding="utf-8") as f:
            cfg = json.load(f)
        if cfg.get("url"):
            return cfg["url"], cfg.get("token", "")
        return "http://127.0.0.1:%s/v1/embeddings" % cfg["port"], cfg.get("token", "")
    raise RuntimeError("没有嵌入服务配置（设置 MEMORY_EMBED_URL 或创建 embedding-service.json）")


def _post(url, token, payload, timeout=TIMEOUT):
    import urllib.request
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def embed_texts(texts, model=None, timeout=TIMEOUT):
    """返回 list[np.ndarray(float32, 已 L2 归一化)]，顺序和输入一致。"""
    import numpy as np
    model = model or MODEL
    url, token = load_cfg()
    d = _post(url, token, {"model": model, "input": list(texts)}, timeout=timeout)
    items = d.get("data")
    if not isinstance(items, list) or len(items) != len(texts):
        raise RuntimeError("嵌入服务返回条数不对: %r" % (len(items) if isinstance(items, list) else items))
    if all(isinstance(it, dict) and "index" in it for it in items):
        items = sorted(items, key=lambda it: it["index"])
    out = []
    for it in items:
        a = np.asarray(it["embedding"], dtype=np.float32)
        n = float(np.linalg.norm(a))
        if n > 0:
            a = a / n
        out.append(a)
    return out


def embed_one(text, model=None, timeout=8):
    """查询用：失败返回 None（不抛错），给 search.py 安静降级。"""
    try:
        out = embed_texts([text], model=model, timeout=timeout)
        return out[0] if out else None
    except Exception:
        return None


def text_hash(text):
    return hashlib.sha1((text or "").encode("utf-8")).hexdigest()


def vec_stats(conn):
    conn.execute(VEC_SCHEMA)
    total = conn.execute("SELECT COUNT(*) FROM vec").fetchone()[0]
    by_model = conn.execute("SELECT model, COUNT(*) FROM vec GROUP BY model").fetchall()
    return {"vec_rows": total, "by_model": [list(x) for x in by_model]}


def build(full=False):
    import numpy as np
    conn = sqlite3.connect(DB)
    conn.execute(VEC_SCHEMA)
    if full:
        conn.execute("DELETE FROM vec")
        conn.commit()
    conn.execute("DELETE FROM vec WHERE model<>? OR dim<>?", (MODEL, DIM))
    conn.commit()
    old = {r[0]: (r[1], r[2]) for r in conn.execute("SELECT id, hash, model FROM vec").fetchall()}

    entries = conn.execute("SELECT id, text FROM entries ORDER BY id").fetchall()
    todo = []
    skipped = 0
    for eid, text in entries:
        h = text_hash(text)
        if eid in old and old[eid][0] == h and old[eid][1] == MODEL:
            skipped += 1
        else:
            todo.append((eid, h, text))

    t0 = time.time()
    done = 0
    batches = 0
    for i in range(0, len(todo), BATCH):
        chunk = todo[i:i + BATCH]
        texts = [(t or " ").strip()[:2000] or " " for _, _, t in chunk]
        tb = time.time()
        last_err = None
        vecs = None
        for attempt in range(3):
            try:
                vecs = embed_texts(texts)
                break
            except Exception as e:
                last_err = e
                time.sleep(2)
        if vecs is None:
            conn.commit()
            conn.close()
            raise SystemExit("嵌入服务失败（第 %d 批）: %r" % (batches + 1, last_err))
        dim = len(vecs[0])
        if dim != DIM:
            conn.close()
            raise SystemExit("维度不对：期望 %d，拿到 %d（模型换了吗？改 MEMORY_EMBED_DIM）" % (DIM, dim))
        ts = now_str()
        conn.executemany(
            "INSERT OR REPLACE INTO vec(id, model, dim, v, hash, updated_at) VALUES(?,?,?,?,?,?)",
            [(eid, MODEL, dim, v.astype(np.float32).tobytes(), h, ts) for (eid, h, _), v in zip(chunk, vecs)],
        )
        conn.commit()
        batches += 1
        done += len(chunk)
        print(json.dumps({"batch": batches, "n": len(chunk), "sec": round(time.time() - tb, 1)}, ensure_ascii=False), flush=True)

    conn.execute("DELETE FROM vec WHERE id NOT IN (SELECT id FROM entries)")
    conn.commit()
    st = vec_stats(conn)
    conn.close()
    out = {
        "model": MODEL, "dim": DIM, "batch_size": BATCH,
        "entries": len(entries), "embedded_now": done, "skipped_unchanged": skipped,
        "batches": batches, "total_sec": round(time.time() - t0, 1),
    }
    out.update(st)
    print(json.dumps(out, ensure_ascii=False))
    return out


if __name__ == "__main__":
    args = sys.argv[1:]
    if "--stats" in args:
        c = sqlite3.connect(DB)
        print(json.dumps(vec_stats(c), ensure_ascii=False))
        c.close()
    else:
        build(full="--full" in args)
