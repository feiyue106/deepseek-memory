# -*- coding: utf-8 -*-
"""记忆系统 v1.2 入库打分（纯规则，本地算，不联网）

用法:
  python score.py "原话" ["原话2" ...]
  python score.py --stdin            # 每行一条

三档结论（分数线先定死，跑一周周末复盘再调权重）:
  IN_THRESHOLD = 5       >= 5  过线，入库
  PENDING_THRESHOLD = 4  4     擦边，进「待定」
  < 4                          不入库

加分（同类只算一次）:
  +3 日期/时间  今天/明天/周几/几月几号/几点/18:00/2026-12-16 …
  +2 数字/数量  阿拉伯数字、中文数量词（三天、两期、十块、两次 …）
  +4 约定/安排  约定/说好/定在/记得/提醒/要发/要投/截止/安排/排期/决定/以后都/改到 …
  +4 喜好/厌恶  喜欢/最爱/爱吃/讨厌/不吃/只认/受不了/习惯/忌口/yyds …
  +2 名字/专名  names.txt 里的人名（可选文件）、@某人、引号里的名字、叫XX、英文词
  +3 重要/指令  记住/重要/别忘/一定要/必须/不许/不能 …
  +1 句子够长   去掉空白后 >= 6 字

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

IN_THRESHOLD = 5
PENDING_THRESHOLD = 4
LEN_BONUS_MIN = 6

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

IMPORTANT_RE = re.compile(r"记住|记一下|记下来|重要|千万别忘|一定要|必须|不许|不能忘|别忘了|先别|先不要|不要|不能")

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
    "好好", "行行", "在吗", "干嘛", "干嘛呢", "吃了没", "吃了吗", "。。。", "...", "乐", "？", "？", "呢",
}

QUOTED_RE = re.compile(r"[「“\"《]([\u4e00-\u9fa5A-Za-z0-9]{2,12})[」”\"》]")
AT_RE = re.compile(r"@([\u4e00-\u9fa5A-Za-z0-9_]{1,16})")
CALLED_RE = re.compile(r"(?:叫做|名叫|名字叫?是?|改名叫?|取名叫?|叫)\s*([\u4e00-\u9fa5A-Za-z0-9]{2,8})")
LATIN_RE = re.compile(r"(?<![A-Za-z0-9_.-])[A-Za-z][A-Za-z0-9_-]{2,}(?![A-Za-z0-9_.-])")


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


def hit_names(text, names):
    """命中名字/专名 -> 说明"""
    for n in names or []:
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


def score_text(text, names=None):
    """返回 {text, score, verdict, reasons:[{rule,delta}], blocked}"""
    s = (text or "").strip()
    reasons = []
    if not s:
        return {"text": s, "score": 0, "verdict": "不入库", "blocked": "空文本", "reasons": []}
    if is_question(s):
        return {"text": s, "score": 0, "verdict": "不入库", "blocked": "问句不加分",
                "reasons": [{"rule": "问句", "delta": 0}]}
    if is_joke(s):
        return {"text": s, "score": 0, "verdict": "不入库", "blocked": "玩笑不加分",
                "reasons": [{"rule": "玩笑", "delta": 0}]}
    if s in FILLER:
        return {"text": s, "score": 0, "verdict": "不入库", "blocked": "闲话不加分",
                "reasons": [{"rule": "闲话", "delta": 0}]}

    total = 0
    if DATE_RE.search(s):
        total += 3
        reasons.append({"rule": "日期/时间", "delta": 3})
    if NUMBER_RE.search(s):
        total += 2
        reasons.append({"rule": "数字/数量", "delta": 2})
    if COMMIT_RE.search(s):
        total += 4
        reasons.append({"rule": "约定/安排", "delta": 4})
    if PREF_RE.search(s):
        total += 4
        reasons.append({"rule": "喜好/厌恶", "delta": 4})
    if IMPORTANT_RE.search(s):
        total += 3
        reasons.append({"rule": "重要/指令", "delta": 3})
    nm = hit_names(s, names if names is not None else load_names())
    if nm:
        total += 2
        reasons.append({"rule": "名字/专名", "delta": 2, "hit": nm})
    if len(re.sub(r"\s+", "", s)) >= LEN_BONUS_MIN:
        total += 1
        reasons.append({"rule": "句子够长", "delta": 1})

    if total >= IN_THRESHOLD:
        verdict = "入库"
    elif total >= PENDING_THRESHOLD:
        verdict = "待定"
    else:
        verdict = "不入库"
    return {"text": s, "score": total, "verdict": verdict,
            "blocked": "" if reasons else "闲话/没命中加分规则", "reasons": reasons}


def format_result(r):
    parts = []
    for x in r["reasons"]:
        extra = ("=" + x["hit"]) if x.get("hit") else ""
        parts.append(f"{x['rule']}{extra} {x['delta']:+d}")
    tail = (" · " + r["blocked"]) if r.get("blocked") else ""
    detail = " ; ".join(parts) if parts else "—"
    return f"[{r['verdict']} {r['score']}分] {detail}{tail} | {r['text']}"


def main():
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help", "help"):
        print(__doc__.strip())
        return
    names = load_names()
    if args[0] == "--stdin":
        for line in sys.stdin:
            line = line.rstrip("\n")
            if line.strip():
                print(format_result(score_text(line, names)))
        return
    for a in args:
        print(format_result(score_text(a, names)))


if __name__ == "__main__":
    main()
