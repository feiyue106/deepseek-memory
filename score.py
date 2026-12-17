# -*- coding: utf-8 -*-
"""记忆系统 v1.3 入库打分（纯规则，本地算，不联网；权重和分数线在 score_config.json）

用法:
  python score.py "原话" ["原话2" ...]
  python score.py --stdin            # 每行一条

配置（同目录 score_config.json，可用环境变量 MEMORY_SCORE_CONFIG 指定别的文件）:
  in_threshold / pending_threshold   分数线（默认 >=5 入库，>=4 进「待定」，<4 不入库）
  weights                            每一类的加分（可正可负，0 = 不额外加分）
  extra_words                        在内置词表之外自己补的词（每类一个数组）
  len_bonus_min                      「句子够长」加分的字数门槛（默认 6）

默认权重（面向轻度聊天陪伴；喜好/约定/关系/重要日子/日常 都 >= 干活类）:
  +4 约定/安排   +4 喜好/厌恶   +5 重要日子   +5 日常/吃饭   +5 心情/身体
  +3 日期/时间   +3 关系/陪伴   +3 重要/指令   +3 想法/主意   +2 名字/专名   +1 数字/数量
  +1 句子够长    +0 干活类（项目/进度/任务/代码…，默认只是 0 分项，可在配置里调）

不加分（直接判「不入库」）:
  问句：带 ?/？、以 吗/呢/嘛 结尾、或以 为什么/怎么/是不是/能不能/几点 … 开头
  玩笑：哈哈/笑死/233/hhh/绷不住/离谱/狗头/表情 …
  闲话/应答：嗯/哦/好/行/在/谢谢/晚安/ok …，或哪条规则都没命中的短句
  （问句和玩笑按约定「不加分」：不管里面有没有数字日期，都判不入库；确实要记就 --force）
"""
import os
import re
import sys
import json

sys.stdout.reconfigure(encoding="utf-8")

HERE = os.path.dirname(os.path.abspath(__file__))
NAMES_FILE = os.path.join(HERE, "names.txt")
CONFIG_FILE = os.path.join(HERE, "score_config.json")

# ---------- 默认配置（score_config.json 缺的键或文件时用它兜底） ----------
DEFAULT_CONFIG = {
    "in_threshold": 5,
    "pending_threshold": 4,
    "len_bonus_min": 6,
    "weights": {
        "date_time": 3,
        "number": 1,
        "commit": 4,
        "preference": 4,
        "relationship": 3,
        "important_day": 5,
        "daily_life": 5,
        "mood_body": 5,
        "important": 3,
        "idea": 3,
        "name": 2,
        "work": 0,
        "long_sentence": 1,
    },
    "extra_words": {},
}

RULE_LABELS = {
    "date_time": "日期/时间",
    "number": "数字/数量",
    "commit": "约定/安排",
    "preference": "喜好/厌恶",
    "relationship": "关系/陪伴",
    "important_day": "重要日子",
    "daily_life": "日常/吃饭",
    "mood_body": "心情/身体",
    "important": "重要/指令",
    "idea": "想法/主意",
    "name": "名字/专名",
    "work": "干活类",
    "long_sentence": "句子够长",
}

# 兼容旧引用（v1.2 代码里直接看过这两个名字）；实际以 load_config() 为准
IN_THRESHOLD = DEFAULT_CONFIG["in_threshold"]
PENDING_THRESHOLD = DEFAULT_CONFIG["pending_threshold"]
LEN_BONUS_MIN = DEFAULT_CONFIG["len_bonus_min"]

DATE_RE = re.compile(
    r"(大前天|前天|昨天|昨晚|今天|今晚|今早|今儿|今下午|明天|明天早上|明晚|明早|明儿|明下午|大后天|后天)"
    r"|(周[一二三四五六日天]|星期[一二三四五六日天]|礼拜[一二三四五六日天])"
    r"|((下下|下|这|上)(周|星期|礼拜|个月))"
    r"|(下周|本周|这周|上周|下个月|这个月|上个月|月底|月初|年底|明年|去年|周末)"
    r"|(\d{4}[-/.]\d{1,2}([-/.]\d{1,2})?)"
    r"|(\d{1,2}月\d{1,2}[日号]?)"
    r"|([一二三四五六七八九十]{1,3}月[一二三四五六七八九十\d]{1,3}[日号])"
    r"|(\d{1,2}[日号](?![楼]))"
    r"|(\d{1,2}[:：]\d{2})"
    r"|((?<![有这那差快好大小])"
    r"(十[一二]?|[零二两三四五六七八九\d])[点时](钟|整|半|[零一二三四五六七八九十\d]{1,3}分?)?)"
    r"|((上午|下午|晚上|中午|早上|凌晨|傍晚|半夜)[零一二三四五六七八九十\d]{1,3}[点时])"
)

NUMBER_RE = re.compile(
    r"\d+"
    r"|([一二两三四五六七八九十百千万半]+(个|次|天|年|月|日|号|本|张|期|篇|首|条|件|份|块|元|角|岁|斤|克"
    r"|公里|米|分钟|小时|周|层|楼|集|章|页|步|版|局|秒|%|％|倍))"
)

COMMIT_RE = re.compile(
    r"约定|说好|说定了|定好|定了|定在|定到|安排|计划|(?<![我还你])记得|记着|别忘|不要忘|提醒|截止|ddl"
    r"|排到|排在|排期|排后面|约好|约了|答应|到时候|准时|要发|要投|要交|要写|要拍"
    r"|日程|打卡|跟进|盯紧|盯一下|盯着点|盯进度|决定|以后都|以后不|从现在起|以后改|改成|不发了"
    r"|推迟|挪到|推到|改到|改天|务必|排好"
)

PREF_RE = re.compile(
    r"喜欢|喜爱|最爱|爱吃|爱喝|爱看|爱玩|爱听|超爱|特别喜欢|最喜欢|讨厌|不喜欢|不爱"
    r"|不吃|不喝|受不了|只认|只吃|只喝|从来不吃|从来不|习惯|偏好|口味|忌口|过敏|不能吃|不能喝"
    r"|yyds|永远的神|本命|心头好"
)

RELATION_RE = re.compile(
    r"我们|咱|一起|陪我|陪着|抱抱|抱一下|亲亲|想你|爱你|喜欢和你|朋友|对象|老婆|老公"
    r"|男朋友|女朋友|闺蜜|兄弟|称呼|叫我|喊我|关系|约会|牵手|黏人|撒娇"
)

IMPORTANT_DAY_RE = re.compile(
    r"生日|纪念日|周年|忌日|节日|过年|春节|除夕|中秋|端午|国庆|元旦|情人节|七夕|圣诞"
    r"|跨年|百天|满月|结婚纪念|重要日子"
)

DAILY_LIFE_RE = re.compile(
    r"吃饭|早饭|午饭|晚饭|早餐|午餐|晚餐|夜宵|宵夜|吃了|吃点|好吃|难吃|喝|奶茶|咖啡|做饭|做菜"
    r"|点菜|买菜|米饭|白米饭|水果|零食|饿|饱|外卖|超市|逛街|散步|出门|回家|洗澡|睡觉|起床"
    r"|睡醒|下雨|下雪|天气|晒太阳|剪头发|洗衣服|快递|路上|堵车|猫|狗|买了"
)

MOOD_BODY_RE = re.compile(
    r"好累|太累|很累|有点累|累死|累了|累坏|心累|好困|太困|很困|困死|困了|犯困|有点困"
    r"|疼|痛|不舒服|生病|感冒|发烧|难受|心情|开心|高兴|难过|想哭|哭了|委屈|生气"
    r"|好烦|烦死|烦躁|心烦|很烦|有点烦|焦虑|压力|失眠|身体|疲惫|没力气|例假|姨妈"
    r"|胖了|瘦了|吃药|医院|体检|睡不好|噩梦|头晕|腰酸|咳嗽"
)

IMPORTANT_RE = re.compile(r"记住|记一下|记下来|重要|千万别忘|一定要|必须|不许|不能忘|别忘了|先别|先不要|不要|不能")

WORK_RE = re.compile(
    r"项目|进度|任务|代码|脚本|接口|版本|部署|上线|重构|修好|改好|接缝|编译|测试|bug|报错"
    r"|排期|交付|需求|开发|服务器|数据库|发布|推送|commit|分支|合并|日志|配置|权重|阈值"
    r"|函数|模块|插件|网站|页面|联调|排查|修复|做完|搞定|跑通|写完"
)

IDEA_RE = re.compile(
    r"想法|主意|点子|思路|灵感|设想|构想|脑洞|想做|想要做|想弄|想搞|想给|想加|想试试|想试|想到一个|想到个"
    r"|觉得可以|可以考虑|不如|要不要试|方案|方向|琢磨|琢磨过|新点子|idea"
)

JOKE_RE = re.compile(
    r"(哈{2,}|笑死|笑嘻|嘻嘻|嘿嘿|呵呵|2333?|hhh+|绷不住|蚌埠住|乐死|离谱|绝了|6{3,}|牛批|牛[逼比]"
    r"|狗头|doge|🤣|😂|😅|😆|乐子|整活|开玩笑|逗你|笑喷"
    r"|草(?![莓原稿图]))"
)

Q_MARK = re.compile(r"[?？]")
Q_TAIL = re.compile(r"(吗|呢|嘛)[\s。.!！~～…]*$")
Q_START = re.compile(
    r"^(请问|问一下|为什么|为啥|为何|怎么|怎样|咋|是不是|是否|能否|能不能|可不可以|会不会|有没有|要不要"
    r"|几点|几号|几时|多少|哪|谁|啥|什么|如何)"
)
Q_WORD = re.compile(r"(为什么|为啥|怎么|怎样|咋样|是不是|能不能|可不可以|会不会|有没有|要不要|什么|啥|哪|谁|几点|多少|如何)")

FILLER = {
    "嗯", "哦", "好", "行", "在", "啊", "？", "?", "什么", "谢谢", "晚安", "早安", "早", "收到", "ok", "OK",
    "没事", "哈哈", "哈哈哈", "6", "1", "好的", "好滴", "可以", "对", "是的", "没有", "不是", "嗯嗯", "哦哦",
    "好好", "行行", "在吗", "干嘛", "干嘛呢", "吃了没", "吃了吗", "。。。", "...", "乐", "呢",
}

QUOTED_RE = re.compile(r"[「“\"《]([\u4e00-\u9fa5A-Za-z0-9]{2,12})[」”\"》]")
AT_RE = re.compile(r"@([\u4e00-\u9fa5A-Za-z0-9_]{1,16})")
CALLED_RE = re.compile(r"(?:叫做|名叫|名字叫?是?|改名叫?|取名叫?|叫)\s*([\u4e00-\u9fa5A-Za-z0-9]{2,8})")
LATIN_RE = re.compile(r"(?<![A-Za-z0-9_.-])[A-Za-z][A-Za-z0-9_-]{2,}(?![A-Za-z0-9_.-])")

CATEGORY_PATTERNS = {
    "date_time": DATE_RE,
    "number": NUMBER_RE,
    "commit": COMMIT_RE,
    "preference": PREF_RE,
    "relationship": RELATION_RE,
    "important_day": IMPORTANT_DAY_RE,
    "daily_life": DAILY_LIFE_RE,
    "mood_body": MOOD_BODY_RE,
    "important": IMPORTANT_RE,
    "idea": IDEA_RE,
    "work": WORK_RE,
}


def config_path(path=None):
    return path or os.environ.get("MEMORY_SCORE_CONFIG") or CONFIG_FILE


def load_config(path=None):
    """读 score_config.json；缺的键用 DEFAULT_CONFIG 补，读坏了就回退默认值。"""
    cfg = {
        "in_threshold": DEFAULT_CONFIG["in_threshold"],
        "pending_threshold": DEFAULT_CONFIG["pending_threshold"],
        "len_bonus_min": DEFAULT_CONFIG["len_bonus_min"],
        "weights": dict(DEFAULT_CONFIG["weights"]),
        "extra_words": {},
    }
    p = config_path(path)
    if os.path.exists(p):
        try:
            with open(p, encoding="utf-8") as f:
                raw = json.load(f)
            for k in ("in_threshold", "pending_threshold", "len_bonus_min"):
                if isinstance(raw.get(k), (int, float)):
                    cfg[k] = raw[k]
            if isinstance(raw.get("weights"), dict):
                for k, v in raw["weights"].items():
                    if isinstance(v, (int, float)):
                        cfg["weights"][k] = v
            if isinstance(raw.get("extra_words"), dict):
                for k, v in raw["extra_words"].items():
                    if isinstance(v, list):
                        cfg["extra_words"][k] = [str(x).strip() for x in v if str(x).strip()]
        except Exception as e:
            sys.stderr.write(f"[score] 读 {os.path.basename(p)} 失败，用默认配置: {e}\n")
    return cfg


def save_config(cfg, path=None):
    """写回 score_config.json（保留 _说明 等未知键；供 adjust.py 改权重用）。"""
    p = config_path(path)
    out = {}
    if os.path.exists(p):
        try:
            with open(p, encoding="utf-8") as f:
                out = json.load(f)
        except Exception:
            out = {}
    if not isinstance(out, dict):
        out = {}
    out.setdefault("_说明", "记忆库入库打分配置（v1.3）。in_threshold 入库线；pending_threshold 待定线；weights 各类加分；extra_words 自己补的词。")
    out["in_threshold"] = cfg.get("in_threshold", DEFAULT_CONFIG["in_threshold"])
    out["pending_threshold"] = cfg.get("pending_threshold", DEFAULT_CONFIG["pending_threshold"])
    out["len_bonus_min"] = cfg.get("len_bonus_min", DEFAULT_CONFIG["len_bonus_min"])
    out["weights"] = cfg.get("weights", {})
    if cfg.get("extra_words"):
        out["extra_words"] = cfg["extra_words"]
    else:
        out.setdefault("extra_words", {})
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, p)
    return p


def load_names(path=None):
    path = path or NAMES_FILE
    names = []
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            w = line.split("#", 1)[0].strip()
            if w and w not in names:
                names.append(w)
    return names


def is_question(text):
    s = (text or "").strip()
    if not s:
        return False
    if Q_MARK.search(s):
        return True
    if Q_TAIL.search(s):
        return True
    if Q_START.search(s):
        return True
    if Q_WORD.search(s) and re.search(r"(吗|呢|么|呀|啊)\s*$", s):
        return True
    return False


def is_joke(text):
    return bool(JOKE_RE.search(text or ""))


def hit_names(text, names, extra_words=None):
    """命中名字/专名 -> 说明"""
    for n in names or []:
        if n and n in text:
            return n
    for n in extra_words or []:
        if n and n in text:
            return n
    m = AT_RE.search(text)
    if m:
        return "@" + m.group(1)
    m = QUOTED_RE.search(text)
    if m:
        return m.group(1)
    m = CALLED_RE.search(text)
    if m and not m.group(1).startswith(("什么", "啥", "我", "你")):
        return m.group(1)
    m = LATIN_RE.search(text)
    if m:
        return m.group(0)
    return None


def _num(v):
    """整数值的 float 存成 int，方便显示 +3 而不是 +3.0"""
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return v


def score_text(text, names=None, config=None):
    """返回 {text, score, verdict, reasons:[{rule,label,delta,hit?}], blocked}"""
    cfg = config or load_config()
    weights = cfg.get("weights", {})
    extra = cfg.get("extra_words", {})
    in_th = cfg.get("in_threshold", 5)
    pend_th = cfg.get("pending_threshold", 4)
    len_min = cfg.get("len_bonus_min", 6)

    s = (text or "").strip()
    reasons = []
    if not s:
        return {"text": s, "score": 0, "verdict": "不入库", "blocked": "空文本", "reasons": []}
    if is_question(s):
        return {"text": s, "score": 0, "verdict": "不入库", "blocked": "问句不加分",
                "reasons": [{"rule": "问句", "label": "问句", "delta": 0}]}
    if is_joke(s):
        return {"text": s, "score": 0, "verdict": "不入库", "blocked": "玩笑不加分",
                "reasons": [{"rule": "玩笑", "label": "玩笑", "delta": 0}]}
    if s in FILLER:
        return {"text": s, "score": 0, "verdict": "不入库", "blocked": "闲话不加分",
                "reasons": [{"rule": "闲话", "label": "闲话", "delta": 0}]}

    total = 0
    for key in ("date_time", "number", "commit", "preference", "relationship", "important_day",
                "daily_life", "mood_body", "important", "idea", "name", "work"):
        if key == "name":
            nm = hit_names(s, names if names is not None else load_names(), extra.get("name", []))
            if nm:
                w = _num(weights.get("name", 2))
                total += w
                reasons.append({"rule": "name", "label": RULE_LABELS["name"], "delta": w, "hit": nm})
            continue
        pat = CATEGORY_PATTERNS.get(key)
        matched = bool(pat and pat.search(s)) or any(w in s for w in extra.get(key, []))
        if matched:
            w = _num(weights.get(key, 0))
            total += w
            reasons.append({"rule": key, "label": RULE_LABELS[key], "delta": w})

    if len(re.sub(r"\s+", "", s)) >= len_min:
        w = _num(weights.get("long_sentence", 1))
        total += w
        reasons.append({"rule": "long_sentence", "label": RULE_LABELS["long_sentence"], "delta": w})

    total = _num(total)
    if total >= in_th:
        verdict = "入库"
    elif total >= pend_th:
        verdict = "待定"
    else:
        verdict = "不入库"
    return {"text": s, "score": total, "verdict": verdict,
            "blocked": "" if reasons else "闲话/没命中加分规则", "reasons": reasons}


def fmt_delta(v):
    v = _num(v)
    if isinstance(v, float):
        return f"{v:+g}"
    return f"{v:+d}"


def format_result(r):
    parts = []
    for x in r["reasons"]:
        extra = ("=" + x["hit"]) if x.get("hit") else ""
        label = x.get("label") or RULE_LABELS.get(x.get("rule"), x.get("rule") or "?")
        parts.append(f"{label}{extra} {fmt_delta(x['delta'])}")
    tail = (" · " + r["blocked"]) if r.get("blocked") else ""
    detail = " ; ".join(parts) if parts else "—"
    return f"[{r['verdict']} {r['score']}分] {detail}{tail} | {r['text']}"


def main():
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help", "help"):
        print(__doc__.strip())
        return
    names = load_names()
    cfg = load_config()
    if args[0] == "--stdin":
        for line in sys.stdin:
            line = line.rstrip("\n")
            if line.strip():
                print(format_result(score_text(line, names, cfg)))
        return
    for a in args:
        print(format_result(score_text(a, names, cfg)))


if __name__ == "__main__":
    main()
