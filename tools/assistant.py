"""剧探更新助手：双击「更新助手.bat」就会运行这个文件。

网站上始终只放数据最好的 150 部（怎么排看 tools/library.py）。它做五件事：
  1. 用你电脑上已登录抖音的 Ego 浏览器搜新剧（只读，不点赞不关注不下载），再打开作者主页核对：
     缺集的、只有第一集火的、疑似二创或引流的，直接筛掉。
  2. 刷新排在最后的 30 部，另外轮着看 15 部别的剧和 5 部已下架的：补新的一集，更新点赞和播放量，
     超过 60 天没更新的标成「久未更新」（「已完结」只有作者明说才算，助手不会自己标）。
  3. 重新排名：已下架的剧数据涨回来了，就自动顶掉最后一名；被顶掉的移到 data/archive.json，资料保留。
  4. 数据比最后一名好的新剧写进报告里的「可以进来的新剧」。是不是真人、是不是二创要人看一眼，
     简介和封面也要有人写，所以新剧等你点头后再加；加进来时同样顶掉最后一名（library.py trim）。
  5. 改动前先备份，改完检查数据，然后发布到 GitHub（网站会自动更新），最后打开一份报告给你看。

抖音弹出验证时助手会停下，并把浏览器里「剧探 更新助手」这个任务交到你手上。你到 Ego 浏览器里手动通过，
再双击一次，助手会把任务接回来，从停下的地方接着读。

可选参数（平时用不到）：
    --only id1,id2     只检查这几部
    --no-find-new      不搜索新剧
    --all              把库里的剧全部看一遍（很久，平时用不到）
    --no-browser       不开浏览器，只用今天已经读到的内容重新比对
    --dry-run          只出报告，不改数据
    --no-open          不自动打开报告
    --no-publish       只改你电脑上的这份，不发布到 GitHub

同一时间只会有一个助手在跑（定时更新和手动双击不会撞车）。每次跑完把结果记在 _update/last-run.json，
定时更新（tools/auto.py）靠它知道上次成功是什么时候。定时更新运行助手时会带上 --unattended（没人在电脑前）：
这时浏览器里的任务如果在你手上（比如上次的验证还没过），助手不会自己把它拿回来，只记一笔、等你来。
返回码：0 正常；1 数据检查没通过，没保存；2 被抖音的验证拦住，或者浏览器里的任务在你手上；3 另一个助手正在运行；
4 浏览器中途出了问题，或者没发布成功；5 更新期间数据文件被别人改过，没保存；6 Ego 浏览器连不上，什么都没读。
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import html
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build  # noqa: E402
import library  # noqa: E402
import runlock  # noqa: E402

ROOT = build.ROOT
TZ = dt.timezone(dt.timedelta(hours=8))
STALE_DAYS = 60
HOT_LIKES = 100_000  # 搜索到的新剧，点赞过 10 万才提醒
TAIL, ROTATE, ARCHIVED = 30, 15, 5  # 每次刷新：最后 30 名 + 轮换 15 部 + 已下架 5 部
MAX_CANDS = 12  # 每次最多核对几部新剧
WEAK = 5_000  # 第 2 集起的普通一集、最近三集都要高于这个数
SESSION_MS = 600_000  # 读页面的脚本一段最长跑这么久，到点 Ego 自己会把它停掉（这是 Ego 允许的上限）
CHUNK_BUDGET_MS = 150_000  # 一段里读了这么久，就不再开始读新的一个，留给下一段
JOB_MS = 240_000  # 一部剧（一组页面）最多读这么久，再久就算这部没读成
GRACE_SECONDS = 60  # 比 Ego 自己的时限再多等这么久还不结束，助手就把这一段停掉
MAX_STRIKES = 3  # 一段没正常结束（卡死、浏览器没回应）累计这么多次，就不再试了
STRIKE_WAIT_SECONDS = 15  # 一段没正常结束以后，等这么久再叫下一段
TAIL_SECONDS = 2  # 读页面的时候，隔这么久看一眼进度
READY_TRIES = 6  # 浏览器没开的话，第一问会把它叫起来，但它要一会儿才准备好（刚开机时更久）：隔一阵再问，一共问这么多次
READY_WAIT_SECONDS = 20  # 两次问之间等这么久
READY_SECONDS = 180  # 开始前先问一声 Ego 浏览器在不在，最多等这么久
SLEEP_GAP_SECONDS = 120  # 两次看之间隔了这么久以上，说明电脑中间睡着了
GOOD_SHARE = 0.8  # 要检查的剧里至少读成这么多，这次才算一次完整的更新
BAD_RE = re.compile(r"二创|同人|红果|番茄|知乎|萌宠|付费|全集免费|小说推文|真人短剧")
EXTRA_RE = re.compile(r"合集|纯享|完整版|精剪|连看|花絮|预告|番外|特别篇|电影版|彩蛋|片花|幕后|Q&A|\d+\s*分钟", re.I)
RANGE_RE = re.compile(r"(?:EP|P|第)\s*\d+\s*集?\s*[-—–~～至到]\s*(?:EP|第)?\s*\d+|\d+\s*[-—–~～至到]\s*\d+\s*集", re.I)  # 合并版：EP01-EP03
CREDIT_RE = re.compile(r"[「『【\[（(]\s*本(?:作品|视频|片|内容)[^」』】\]）)]{0,40}[」』】\]）)]")  # 【本作品使用@某某制作】这类声明
REMARK = r"(?:违规)?(?:重发|重传|补发|补档|重新上传|重新发布|修改版|修订版|修正版|重制版|重置版|重写版|合规版|过审版)(?:了一版)?"
NOISE_RE = re.compile(REMARK +
                      r"|修改|(?:已?更新|上线)(?:啦|了|咯|喽)?|(?:领衔)?主演|久等了?"
                      r"|(?:全片|本片|本视频|本作品)(?:使用|由)?|[与和跟由]")  # 整个标题只剩这种话的，不算标题
# 「自制AI短剧」「原创剧集」「连载系列」这种话不是标题：整句只有它就不要，写在标题前面的就去掉
GENERIC = r"(?:自制|原创|连载)[\w·]{0,10}?(?:剧集|短剧|漫剧|美剧|韩剧|日剧|泰剧|网剧|剧|系列|现偶|古偶|动画|动漫|短片|电影|作品)"
# 作者说这条是重新发的：只当旁证用（集数也对得上的时候才算数），不靠它单独下结论
REDO_RE = re.compile(r"重发|重传|补发|补档|重新\w{0,2}?(?:上传|发布|发|做|剪)|(?:修改|修订|修正|重制|重置|重写|合规|过审|删减)版|违规|限流|下架")
END_RE = re.compile(r"大结局|全剧终|完结篇|最终[集话章回]|终章|全剧完")  # 作者这么写，可能是整部剧完结了（也可能只是一季的结尾）
TITLE_MAX = 40
FAIL_LOUD = 2  # 一部剧连着这么多次更新都没读成，就在报告显眼的地方说一声，并且不再每次都优先去读它
CN_NUM = {c: i for i, c in enumerate("零一二三四五六七八九")}


def is_extra(text: str) -> bool:
    """是不是番外、预告、连看版。正片的介绍里说一句「片尾有彩蛋」的不算（《血契》第 5 集因此被当成过花絮）。"""
    return bool(EXTRA_RE.search(re.sub(r"(?:片尾|结尾|文末|末尾|最后)[^，。！？!?#\s]{0,6}[有藏][^，。！？!?#\s]{0,10}彩蛋", " ", text)))


def num(text: str) -> int | None:
    """'3775.2万' -> 37752000；认不出来就是 None。"""
    m = re.fullmatch(r"\s*([\d.]+)\s*([万亿]?)\s*", text or "")
    if not m:
        return None
    try:
        return round(float(m.group(1)) * {"": 1, "万": 1e4, "亿": 1e8}[m.group(2)])
    except ValueError:
        return None


def show(n: int | None) -> str:
    if n is None:
        return "—"
    if n >= 1e8:
        return f"{n / 1e8:.1f}亿"
    if n >= 1e4:
        return f"{n / 1e4:.1f}万"
    return str(n)


def vid(url: str) -> str:
    m = re.search(r"/video/(\d+)", url or "")
    return m.group(1) if m else ""


def col_id(url: str) -> str:
    m = re.search(r"/collection/(\d+)", url or "")
    return m.group(1) if m else ""


def vid_date(video_id: str) -> str:
    """抖音视频编号的前 32 位就是发布时间。"""
    return dt.datetime.fromtimestamp(int(video_id) >> 32, TZ).date().isoformat()


def cn_to_int(s: str) -> int | None:
    if s.isdigit():
        return int(s)
    if not s or any(c not in "零一二三四五六七八九十百" for c in s):
        return None
    total, cur = 0, 0
    for c in s:
        if c == "百":
            total += (cur or 1) * 100
            cur = 0
        elif c == "十":
            total += (cur or 1) * 10
            cur = 0
        else:
            cur = CN_NUM[c]
    return total + cur


def author_ep(text: str) -> int | None:
    """作者自己写的集数：第八集 / 第 12 集 / EP03。写了「第二季」的不算（季内重新编号）。"""
    # 正片的介绍里说一句「第二季正在筹备」的，不是第二季（《蚀灭者》第 14 集因此漏过）
    text = re.sub(r"第[二三四五六七八九十\d]+季(?:已经?|正在?|也在)?(?:在?筹备|在?制作中|即将|预计|敬请期待)", " ", text)
    if re.search(r"第[二三四五六七八九十\d]+季|S\d", text):
        return None
    text = re.sub(r"(?<![A-Za-z])EPO(?=\d)", "EP0", text, flags=re.I)  # 有的作者把 0 打成字母 O
    m = (re.search(r"第\s*([\d零一二三四五六七八九十百]+)\s*集", text) or re.search(r"(?<![A-Za-z])EP\s*\.?\s*(\d+)", text, re.I)
         or re.search(r"(?<![\d\-—~至到全共第零一二三四五六七八九十百这那哪上下每前后几某同另新整半首末尾])(\d{1,3}|[零一二三四五六七八九十百]+)集", text)
         or re.search(r"(?<![A-Za-z])P(\d{1,3})(?!\d)", text) or re.search(r"》\s*(\d{1,3})(?![\d年月分.])", text))
    return cn_to_int(m.group(1)) if m else None


def numbers_in(text: str) -> set[int]:
    """文字里（# 之前）写明的所有集数。写了两个不同集数的（「第十集被限流了，连夜做了第十一集」），哪个才是这条视频就说不准。"""
    t = re.sub(r"(?<![A-Za-z])EPO(?=\d)", "EP0", text.split("#")[0], flags=re.I)
    found = (cn_to_int(a or b) for a, b in
             re.findall(r"第\s*([\d零一二三四五六七八九十百]+)\s*集|(?<![A-Za-z])EP\s*\.?\s*(\d+)", t, flags=re.I))
    return {n for n in found if n}


def local_no(text: str) -> tuple[str, str, int] | None:
    """作者在这一季里写的编号：（第几季，用的什么说法，第几）。author_ep 不认的写法这里认：第二季|07、Ⅱ 第九案、第三话。
    只用来和库里最新的一集比「是不是紧挨着的下一个」（见 apply_one），不能单独当集数用。写了两个编号的不认。"""
    head = re.sub(r"(?<![A-Za-z])EPO(?=\d)", "EP0", text.split("#")[0], flags=re.I)
    season = re.search(r"第\s*([一二三四五六七八九十\d]+)\s*季", head)
    found = {(u, cn_to_int(n)) for n, u in re.findall(r"第\s*([\d零一二三四五六七八九十百]+)\s*([集案话回])", head)}
    found |= {("EP", int(n)) for n in re.findall(r"(?<![A-Za-z])EP\s*\.?\s*(\d{1,3})(?!\d)", head, flags=re.I)}
    if not found:
        found = {("|", int(n)) for n in re.findall(r"[|｜]\s*(\d{1,3})(?![\d万.])", head)}
    if len(found) != 1:
        return None
    unit, n = found.pop()
    return (str(cn_to_int(season.group(1))) if season else "", unit, n) if n else None


def name_pattern(name: str) -> str:
    """剧名的写法：中间的空格可有可无（库里是「OFF LIMITS」，作者有时写成「OFFLIMITS」）。"""
    return r"\s*".join(re.escape(x) for x in name.split())


def clean_text(text: str, drama: dict) -> str:
    """从一条视频的文字里把这一集的标题找出来（不截短）。找不到就是空字符串。"""
    named = re.search(r"(?:第\s*[\d零一二三四五六七八九十百]+\s*集|最终集|大结局|完结篇)\s*[:：]?\s*《([^》]{1,30})》", text)
    if named and re.sub(r"\s", "", named.group(1)).lower() not in {re.sub(r"\s", "", x).lower() for x in (drama["title"], drama.get("aka") or "")}:
        return named.group(1).strip()  # 「第六集《Amor》……」里的书名号是剧名，不是这一集的标题
    names = [name_pattern(n) for n in filter(None, [drama["title"], drama.get("aka")])]
    text = re.sub(r"[【「]\s*抖音[^】」]{0,10}(?:独家|精选)\s*[】」]", " ", text)  # 【抖音精选App独家】
    for name in names:  # 开头别的标签，后面紧跟着剧名的，也整个去掉
        text = re.sub(r"^\s*【[^】]{1,20}】\s*(?=[《「“\"]?\s*" + name + ")", "", text, flags=re.I)
    text = re.sub(r"「本(?:作品|视频)[^」]*」", " ", text)
    text = CREDIT_RE.sub("|", text)  # 这句声明当成分隔：它前面有标题就用前面的，没有就用它后面那句介绍
    text = re.sub(r"《\s*第?\s*[\d零一二三四五六七八九十百]+\s*集\s*》", " ", text)  # 有的作者把集数写在书名号里：《十二集》
    text = re.sub(r"^\s*本(?:作品|视频|片)由\s*@?\w*?\s*(?:制作|生成|创作)", " ", text)
    t = re.split(r"#|@", text)[0]
    t = re.split(r"虚拟演绎|无不良引导|本(?:内容|片|作品|视频)(?:由|使用)|全片[由又]|出现PER|AI生成视频|(?:本故事)?纯属虚构|故事简介|禁搬禁运|已严格按照", t)[0]
    for name in names:  # 《别拆穿他们2》「镇龙钉3」整个去掉；没带书名号的，连紧跟着的季数（隳邪2）一起去掉
        t = re.sub(r"《[^》]*" + name + r"[^》]*》|「[^」]{0,12}" + name + r"[^」]{0,12}」|[《「“\"]?" + name
                   + r"(?:\s*[2-9ⅡⅢⅣⅤ](?![\d集话季部]))?[》」”\"]?", " ", t, flags=re.I)
    t = re.sub(r"[（(【\[]\s*[）)】\]]", " ", t)  # 剧名写在括号里的，去掉剧名就剩一对空括号
    t = re.sub(r"(全片|全集|本视频|本作品|本片)[^|｜。，,]*?(制作|生成)", " ", t)
    t = re.sub(r"第\s*[\d零一二三四五六七八九十百]+\s*集|(?<![A-Za-z])EPO?\s*\.?\s*\d+(?:更新)?|(?<![A-Za-z])P\d{1,3}(?!\d)|^\s*\d{1,3}[\s:：]+|^\s*[零一二三四五六七八九十百]+集", " ", t, flags=re.I)
    season = re.search(r"第\s*([一二三四五六七八九十\d]+)\s*季", t)
    t = re.sub(r"第\s*[一二三四五六七八九十\d]+\s*季", " ", t)
    t = re.sub(r"[|｜]\s*\d{1,3}(?!\d)", "|", t)
    soft = " ，,、|｜:：—-−·　"
    pairs = {"（": "）", "(": ")", "《": "》", "「": "」", "【": "】", "[": "]", "“": "”"}
    emoji = "\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D"

    def edges(p: str) -> str:
        """去掉两头的标点。成对的括号留着（「两百块过生日（上）」），落单的半个去掉；整句被一对括号包着的，把括号剥掉。"""
        while True:
            p = p.strip(soft)
            if not p:
                return p
            if p.count('"') % 2 and (p[0] == '"' or p[-1] == '"'):
                p = p[1:] if p[0] == '"' else p[:-1]
            elif p[0] in pairs and p[-1] == pairs[p[0]] and p.count(p[0]) == 1 and p.count(p[-1]) == 1:
                p = p[1:-1]
            elif p[0] in pairs.values() or (p[0] in pairs and p.count(p[0]) > p.count(pairs[p[0]])):
                p = p[1:]
            elif p[-1] in pairs or (p[-1] in pairs.values() and p.count(p[-1]) > sum(p.count(k) for k, v in pairs.items() if v == p[-1])):
                p = p[:-1]
            else:
                return p

    def tidy(p: str) -> str:
        p = re.sub(r"[（(【\[「《][^）)】\]」》]*$", "", p)  # 末尾只有前半个的括号（后半句被 @、# 截掉了）：连里面的字一起去掉
        p = re.sub(r"\s*(?:全片|本片|本视频|本作品)(?:使用|由)?\s*$|\s+[与和跟由]\s*$", "", p)
        # 去掉集数以后，开头常常剩下一个句号、逗号（「第五集. 林悦……」）：一起去掉，不然标题就成了「.」
        p = edges(re.sub(r"^[\s.。．…,，、;；!！?？~～]+", "", edges(p)))
        p = re.sub(r"^[" + emoji + r"\s]+(?=[^:：\s" + emoji + "])", "", p)  # 开头装饰用的表情符号（后面跟着冒号的是角色，留着）
        p = edges(re.sub(r"^" + GENERIC + r"(?:\s*[:：]\s*|\s+(?=\S))", "", p))  # 「原创现偶 :……」「原创剧集 04」
        p = re.sub(r"^[（(【\[]\s*(?:" + NOISE_RE.pattern + r"|新)\s*[）)】\]]\s*[:：，,]?\s*", "", p)  # 「（修订版）：……」
        p = re.sub(r"^(?:" + REMARK + r"|修改)\s*[-—–:：，,]\s*(?=\S)", "", p)  # 「修改版-上学时谈恋爱叫胡闹」：只去掉写在最前面、后面跟着分隔的
        p = re.sub(r"^[（(]\s*\d{1,3}\s*[)）]\s*|^第[一二三四五六七八九十\d]+部\s*[:：]?\s*", "", p)  # 「（2） 暴雨封校第一夜」「第二部:拜错佛」
        p = re.sub(r"^\d{1,3}\s*[-—–.．、:：]\s*(?=[^\d\s])", "", p)  # 「26-出土」
        return re.sub(r"\s+", " ", re.sub(r"\s+(?=[:：])", "", edges(p))).strip()

    parts = [tidy(p) for p in re.split(r"[|｜丨]", t)]
    t = next((p for p in parts if re.search(r"\w", p) and not re.fullmatch(GENERIC + r"|(?:全新)?(?:AI)?(?:自制|原创)\w{0,8}", p, flags=re.I)), "").rstrip("，,、。")
    if re.fullmatch(r"\d{1,3}", t):  # 只剩一个数字：有「第二季」就写成「第二季 03」，没有就不算标题
        return f"第{season.group(1)}季 {t}" if season else ""
    if re.fullmatch(r"(?:全新)?(?:AI)?(?:自制|原创)\w{0,8}", t, flags=re.I) or NOISE_RE.fullmatch(t.strip("！!~～。. ()（）")):
        return ""
    return t


def shorten(t: str) -> str:
    """标题太长就截短：尽量截在一句话的末尾，不截在半句中间。"""
    if len(t) <= TITLE_MAX:
        return t
    # 能截的地方：标点，或者两个汉字中间的空格（英文名字中间的空格不截）
    cuts = [m.start() for m in re.finditer(r"[，。！？；…,!?;]|(?<=[^\x00-\x7f]) (?=[^\x00-\x7f])", t[:TITLE_MAX]) if m.start() >= 12]
    if not cuts:
        return t[:TITLE_MAX].strip()
    return (t[:cuts[-1] + 1] if t[cuts[-1]] in "！？!?…" else t[:cuts[-1]]).strip()


def clean_title(text: str, drama: dict, ep: int) -> str:
    return shorten(clean_text(text, drama)).rstrip("，,、。") or f"第 {ep} 集"


def alike(stored: str, bare: str) -> bool:
    """库里已有的标题和这条视频清理出来的标题，是不是同一个。库里以前的长标题是硬截在第 40 个字的，
    现在是截在句末，所以一个是另一个的开头也算。"""
    if not stored or not bare or bare == "第 0 集":
        return False
    return stored == bare or (min(len(stored), len(bare)) >= 12 and (stored.startswith(bare) or bare.startswith(stored)))


def plain_name(drama: dict, ep: int) -> str:
    """没有标题的一集叫什么：跟着这部剧里已有的叫法。最近没标题的那一集叫 EP03，新的就叫 EP04；是空着的，新的也空着
    （网站上每一集前面本来就写着「第 N 集」）；没有先例就叫「第 N 集」。"""
    for e in sorted(drama.get("episodes", []), key=lambda e: -e["ep"]):
        t = e.get("title") or ""
        m = re.fullmatch(r"EP(\d+)", t)
        if m and int(m.group(1)) == e["ep"]:
            return f"EP{ep:0{len(m.group(1))}d}"
        if not t:
            return ""
        if re.fullmatch(r"第\s*" + str(e["ep"]) + r"\s*集", t):
            break
    return f"第 {ep} 集"


def episode_title(text: str, drama: dict, ep: int) -> str:
    """新加的一集用什么标题：作者写了标题就用它，没写就跟着这部剧已有的叫法。"""
    title = clean_title(text, drama, ep)
    return plain_name(drama, ep) if title == f"第 {ep} 集" else title


def parse_work(text: str) -> tuple[int | None, str]:
    """主页作品卡片：'置顶 5.3万 《煎饼公主》第八集…' -> (53000, 描述)。"""
    m = re.match(r"^(?:置顶\s+)?([\d.]+[万亿]?)\s+(.*)$", text)
    return (num(m.group(1)), m.group(2)) if m else (None, text)


def mentions(text: str, drama: dict) -> bool:
    flat = re.sub(r"[\s·:：,，.。!！?？\-—_/|｜《》「」]", "", text).lower()
    for name in filter(None, [drama["title"], drama.get("aka")]):
        key = re.sub(r"[\s·:：,，.。!！?？\-—_/|｜《》「」]", "", name).lower()
        if len(key) >= 2 and key in flat:
            return True
    return False


def names_other(text: str) -> bool:
    """文字里用书名号写着一个名字（《第七集》这种只是集数，不算；《闻妻四异第七集》算）。"""
    return any(re.sub(r"第?\s*[\d零一二三四五六七八九十百]+\s*集|EP\s*\.?\s*\d+|\s", "", x, flags=re.I)
               for x in re.findall(r"《([^》]{1,30})》", text))


def read_json(path: Path) -> dict:
    """读一个小的 JSON 文件；没有、写坏了、不是一个对象，都当成空的。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def remaining(work: Path, jobs: dict, run: str) -> dict:
    """还要读哪些：今天没读成功过、这一轮（run）也还没试过的。n / total 是它在整份名单里排第几。"""
    def need(f: Path) -> bool:
        if not f.exists():
            return True
        old = read_json(f)
        return not old or (bool(old.get("error")) and old.get("run") != run)

    dramas, queries, cands = jobs.get("dramas") or [], jobs.get("queries") or [], jobs.get("cands") or []
    return {
        "dramas": [dict(j, n=i, total=len(dramas)) for i, j in enumerate(dramas, 1) if need(work / "out" / f"{j['id']}.json")],
        "queries": [{"q": i, "text": q, "total": len(queries)} for i, q in enumerate(queries, 1) if need(work / "search" / f"{i}.json")],
        "cands": [dict(c, n=i, total=len(cands)) for i, c in enumerate(cands, 1) if need(work / "cand" / f"{c['id']}.json")],
    }


def show_progress(path: Path, seen: int) -> int:
    """把 progress.log 里新写进来的整行显示出来，返回已经显示到第几个字节。"""
    try:
        with path.open("rb") as f:
            f.seek(seen)
            data = f.read()
    except OSError:
        return seen
    cut = data.rfind(b"\n") + 1
    for line in data[:cut].decode("utf-8", "replace").splitlines():
        if line.strip():
            print("  " + line, flush=True)
    return seen + cut


def last_words(text: str) -> str:
    return next((x.strip() for x in reversed(text.splitlines()) if x.strip()), "")[:160]


EGO_HINTS = (  # ego-browser 命令会报的几种错，换成人话
    ("running as administrator", "更新助手是用「管理员身份」启动的，Ego 浏览器不接这样的连接。直接双击「更新助手.bat」就行，不要右键选「以管理员身份运行」"),
    ("Failed to start ego lite", "Ego 浏览器没有开着，助手也没能把它打开。请手动打开 Ego 浏览器，确认里面能正常上抖音"),
    ("Failed to connect", "连不上 Ego 浏览器（它可能没开，或者正在重启、升级）。请打开 Ego 浏览器，确认里面能正常上抖音"),
    ("closed the connection before", "Ego 浏览器中途关掉或者重启了。请把它重新打开，确认里面能正常上抖音"),
    ("has been updated", "Ego 浏览器刚升级过，要把它关掉重新打开一次"),
)


def ego_hint(text: str) -> str:
    return next((hint for key, hint in EGO_HINTS if key in text), "")


def whole_tree(exe: str) -> bool:
    """到时间要停掉 ego-browser 命令的时候，要不要连它启动的子进程一起停。
    命令本身是个 .exe（正常都是）就只停它自己：Ego 浏览器要是被它顺手叫了起来，会算成它的子进程，不能跟着一起关掉；
    带 --session 运行的脚本，命令一停，浏览器里的那一段也跟着停。
    命令要是 .cmd 之类的外壳，真正干活的是外壳里面那一层，就得连着一起停。"""
    return not exe.lower().endswith(".exe")


def ego_ready(exe: str) -> str:
    """开始前先问一声 Ego 浏览器在不在。在就返回空字符串，不在就返回它说的话。
    它没开的话，这一问会把它叫起来，但头一回往往等不到它准备好（2026-12-31 开机后补跑的那次就是这样放弃的），所以多问几次。"""
    for attempt in range(READY_TRIES):
        if attempt:
            time.sleep(READY_WAIT_SECONDS)
        code, text = runlock.call([exe, "nodejs", "-e", "console.log('ego-ready')"], READY_SECONDS, tree=whole_tree(exe))
        if code == 0 and "ego-ready" in text:
            return ""
        if code is None or "running as administrator" in text:  # 已经等了三分钟，或者再问也一样
            break
    return last_words(text) or (f"等了 {READY_SECONDS} 秒没有回应" if code is None else f"什么都没说就退出了（返回码 {code}）")


def run_chunk(exe: str, work: Path, script: Path, session: str) -> tuple[int | None, str]:
    """运行一段，一边等一边把进度显示出来。返回（返回码，ego-browser 命令说的话）。
    比 Ego 自己的时限多等了一阵还不结束的，由助手停掉，这时返回码是 None。"""
    said, progress = work / "ego-output.txt", work / "progress.log"
    seen = progress.stat().st_size if progress.exists() else 0
    limit = SESSION_MS / 1000 + GRACE_SECONDS
    code = None
    with script.open("rb") as stdin, said.open("wb") as out:
        proc = subprocess.Popen([exe, "nodejs", "--session", session, "--timeout-ms", str(SESSION_MS)],
                                stdin=stdin, stdout=out, stderr=subprocess.STDOUT, creationflags=runlock.NO_WINDOW)
        awake, last = 0.0, time.monotonic()
        while True:
            try:
                code = proc.wait(timeout=TAIL_SECONDS)
                break
            except subprocess.TimeoutExpired:
                pass
            seen = show_progress(progress, seen)
            tick = time.monotonic()
            if tick - last < SLEEP_GAP_SECONDS:  # 中间电脑睡着的那一大段不算
                awake += tick - last
            last = tick
            if awake > limit:
                runlock.stop(proc, whole_tree(exe))
                break
    show_progress(progress, seen)
    try:
        return code, said.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return code, ""


def blame(work: Path, run: str, why: str) -> str:
    """一段卡死的时候，把当时正在读的那一个记成没读成（这一轮不再碰它），免得下一段又卡在同一个地方。返回它是谁。"""
    cur = read_json(work / "current.json")
    (work / "current.json").unlink(missing_ok=True)
    stub, name = cur.get("stub"), cur.get("file")
    if cur.get("run") != run or not isinstance(stub, dict) or not isinstance(name, str):
        return ""
    f = Path(name)
    if f.parent.parent != work or f.parent.name not in ("out", "search", "cand") or f.suffix != ".json":
        return ""  # 只往自己的工作文件夹里写
    f.write_text(json.dumps(dict(stub, error=why, run=run), ensure_ascii=False, indent=1), encoding="utf-8")
    return str(stub.get("id") or stub.get("q") or "")


def run_browser(work: Path, jobs: dict, finish: bool = True, take_back: bool = True) -> tuple[str, str]:
    """让 Ego 浏览器把 jobs 里的页面读一遍，读到的内容写在 work 里。一次只读几分钟的一小段（原因写在
    assistant_read.mjs 开头），读完一段再叫下一段。
    finish：都读完以后，要不要把浏览器里的这个任务结束掉。
    take_back：浏览器里的任务在用户手上时要不要接回来。有人双击运行就接；定时自动运行不接，等人来。
    返回（结果，给人看的说明）：ok 读完了 / blocked 遇到验证（说明是停在哪一页）/ user 浏览器里的任务在用户手上 /
    nobrowser Ego 浏览器连不上，什么都没读 / giveup 连着好几个打不开 / error 浏览器那边出了别的问题。"""
    exe = shutil.which("ego-browser")
    if not exe:
        return "nobrowser", "没有找到 Ego 浏览器的命令（ego-browser）。请先装好 Ego lite 并登录抖音。"
    for sub in ("out", "prof", "search", "cand"):
        (work / sub).mkdir(parents=True, exist_ok=True)
    for name in ("BLOCKED.txt", "current.json", "chunk-result.json"):
        (work / name).unlink(missing_ok=True)
    run = secrets.token_hex(8)  # 这一轮的记号（每次调用都不一样）：这一轮试过的，这一轮不再试第二遍
    left = remaining(work, jobs, run)
    count = sum(len(v) for v in left.values())
    if not count and not finish:
        return "ok", ""
    if left["dramas"]:
        done = len(jobs.get("dramas") or []) - len(left["dramas"])
        print("正在用 Ego 浏览器读抖音页面，大约要半个小时。这期间可以去做别的事，不要关 Ego 浏览器。"
              + (f"\n今天已经读好 {done} 部，接着读剩下的 {len(left['dramas'])} 部。" if done else "") + "\n", flush=True)
    silent = ego_ready(exe)
    if silent:
        hint = ego_hint(silent) or "连不上 Ego 浏览器。请打开 Ego 浏览器，确认里面能正常上抖音"
        return "nobrowser", f"{hint}。（它说的是：{silent}）"
    script = work / "run.mjs"
    script.write_text(Path(__file__).with_name("assistant_read.mjs").read_text(encoding="utf-8").replace("__WORK__", work.as_posix()),
                      encoding="utf-8")
    strikes, bad, n = 0, 0, 0
    while True:
        n += 1
        if n > count + MAX_STRIKES + 2:  # 每一段至少读掉一个，正常走不到这里；万一走到了，不能没完没了地转
            return "error", "读页面一直没有进展，助手先停下了，下面的报告只包含已经读到的部分。"
        chunk = dict(left, run=run, budgetMs=CHUNK_BUDGET_MS, jobMs=JOB_MS, takeBack=take_back, finish=finish, bad=bad)
        (work / "chunk.json").write_text(json.dumps(chunk, ensure_ascii=False), encoding="utf-8")
        (work / "chunk-result.json").unlink(missing_ok=True)
        (work / "current.json").unlink(missing_ok=True)
        code, said = run_chunk(exe, work, script, f"dramascout-{run}-{n}")
        res = read_json(work / "chunk-result.json")
        state = res.get("state") if res.get("run") == run else None
        if state in ("more", "done", "blocked", "user", "giveup"):
            try:
                bad = int(res.get("bad") or 0)
            except (TypeError, ValueError):
                bad = 0
            if state == "more":
                left = remaining(work, jobs, run)
                continue
            if state == "done":
                return "ok", ""
            if state == "blocked":
                return "blocked", str(res.get("note") or "")
            if state == "user":
                return "user", ""
            return "giveup", (f"{res.get('note') or '连着好几个页面都没打开'}（多半是断网了，或者抖音暂时打不开、登录掉了），助手先停下了，"
                              "下面的报告只包含已经读到的部分。确认 Ego 浏览器里能正常打开抖音，再运行一次会接着读。")
        # 这一段没有正常结束：卡死被停掉了，或者 ego-browser 命令自己报了错
        wall = work / "BLOCKED.txt"
        if wall.exists():  # 是在遇到验证以后才断的：照样算遇到验证，停下来等人，不能再开一段接着翻页
            return "blocked", wall.read_text(encoding="utf-8", errors="replace")
        strikes += 1
        who = blame(work, run, "读这一个的时候浏览器卡住了")
        if who:
            print(f"  （读「{who}」的时候卡住了，先跳过它）", flush=True)
        words = str(res.get("note") or "") if state == "error" else ""  # 读页面的脚本自己报的错
        hint, words = ego_hint(said + words), words or last_words(said)
        if strikes >= MAX_STRIKES or "running as administrator" in said:
            detail = (f"等了 {round(SESSION_MS / 60000) + 1} 分钟没有回应，已经把它停掉" if code is None
                      else f"它最后说的是：{words}" if words else "它什么都没说就退出了")
            return "error", ((f"{hint}，然后再运行一次会接着读。" if hint
                              else "Ego 浏览器那边连着几次没有正常回应，助手先停下了。确认 Ego 浏览器开着，再运行一次会接着读。")
                             + f"下面的报告只包含已经读到的部分。（{detail}）")
        time.sleep(STRIKE_WAIT_SECONDS)  # Ego 可能正在重启，等一等再叫下一段
        left = remaining(work, jobs, run)


def apply_one(d: dict, out: dict, today: str, notes: dict, others: list | tuple = ()) -> None:
    """把一部剧读到的内容并进数据。notes 收集要写进报告的话。others 是同一个作者在库里的别的剧。"""
    prof = out.get("profile") or {}
    eps_seen = out.get("eps") or []
    works = [(vid(w["href"]), *parse_work(w["text"])) for w in prof.get("works", []) if vid(w["href"])]
    known_eps = {vid(e.get("url", "")): e for e in d.get("episodes", []) if vid(e.get("url", ""))}
    known = set(known_eps) | {vid(x.get("url", "")) for x in d.get("extras", [])}
    known.discard("")
    latest_known = max((vid_date(k) for k in known), default=d.get("premiere") or "0000-00-00")
    # 抖音的视频编号是按发布时间排的：比库里最新那条视频的编号小，就是发得比它早——那些是收这部剧的时候就看过、没要的。
    # （以前是比日期，和最新一集同一天发的下一集会被当成「更早的」丢掉，再也加不进来。）
    newest = max(map(int, known), default=0)
    told = notes.setdefault("told", {})
    fixed, look = notes.setdefault("fixed", []), notes.setdefault("look", [])

    def once(key: str) -> bool:
        """这条提醒是不是头一回说（当天重跑也算头一回）。说过的，以后只列在报告最下面折叠起来的清单里，不再每次都提。"""
        return told.setdefault(key, today) == today

    # 1. 刷新热度
    likes_now: dict[str, int] = {}
    for e in eps_seen:
        n = num(e.get("extra", ""))
        if n is not None:
            likes_now[vid(e["href"])] = n
    for wid, wl, _ in works:
        if wl is not None:
            likes_now.setdefault(wid, wl)
    for k, e in known_eps.items():
        if k in likes_now:
            e["likes"] = likes_now[k]
    heat = d.setdefault("heat", {})
    read_any = False
    m = re.search(r"粉丝\s*\|\s*([\d.]+[万亿]?)", prof.get("head", ""))
    if m and num(m.group(1)) is not None:
        heat["followers"] = num(m.group(1))
        read_any = True
    mine = col_id(d.get("url", ""))
    for c in prof.get("cols", []):
        if mine and col_id(c["href"]) == mine:
            pm = re.search(r"([\d.]+[万亿]?)\s*播放", c["text"])
            if pm and num(pm.group(1)) is not None:
                old = heat.get("plays")
                heat["plays"] = num(pm.group(1))
                read_any = True
                if old and heat["plays"] != old:
                    notes["heat"].append(f"《{d['title']}》合集播放 {show(old)} → {show(heat['plays'])}")

    # 2. 找新的一集
    fresh: dict[str, str] = {}  # 视频编号 -> 描述
    for e in eps_seen:
        fresh.setdefault(vid(e["href"]), e.get("title", ""))
    for wid, _, text in works:
        if wid not in fresh and mentions(text, d):
            fresh[wid] = text
    in_col = {vid(e["href"]) for e in eps_seen}
    work_ids = {wid for wid, _, _ in works}
    seen_text = {wid: text for wid, _, text in works}
    seen_text.update((vid(e["href"]), e.get("title", "")) for e in eps_seen)
    # 库里的每一集，作者自己写的是第几集（这次读到了那条视频的文字才知道）。第二季从 1 重新数的剧，库里是接着往下数的，
    # 所以两个数可以不一样，而且不同的季差得不一样多——不能拿一个差数套整部剧。
    no_of = {e["ep"]: w for e in d.get("episodes", []) if (w := author_ep(seen_text.get(vid(e.get("url", "")), "")))}
    shift = max(no_of) - no_of[max(no_of)] if no_of else 0  # 认得出集数的最新一集差多少
    # 作者有时把刚发的一集删掉重发（「违规重发」「修改版」）：合集里原来那条没了，多出一条集数相同的新视频。
    # 这不是新的一集，是库里那一集换了视频。只在读到了合集的时候才这么认——没有合集，就没法知道哪一条没了。
    lost = {e["ep"]: e for e in d.get("episodes", []) if in_col and vid(e.get("url", "")) and vid(e["url"]) not in in_col}
    # 合集里大半的集都没了，那是作者整理过合集（比如开了新一季），不是重发
    few_lost = len(lost) * 2 < len(d.get("episodes", [])) or (len(lost) == 1 and len(d.get("episodes", [])) > 1)

    def around(n: int) -> set[int]:
        """第 n 集前后最近的、认得出作者集数的那两集，库里的集数比作者写的各多多少。"""
        lower = max((x for x in no_of if x < n), default=None)
        upper = min((x for x in no_of if x > n), default=None)
        return {x - no_of[x] for x in (lower, upper) if x is not None}

    # 「最近几集」从这次加新集之前数起：一次加了好几集的话，边加边数会把本来算最近的那几集挤出去，
    # 它们重发的视频就没人提，甚至被当成新的一集。
    top0 = max((e["ep"] for e in d.get("episodes", [])), default=0)
    swapped = 0
    # 作者偶尔不写剧名、只写「第七集」。平时这种不认（主页上还有他别的片子）；只有它正好是缺的那个集数、
    # 又是在前后两集之间发的，才当成这部剧的——不然网站上会从第 6 集直接跳到第 8 集。见下面「集数跳了」。
    # 读不出点赞数的不算：主页最下面抖音推荐的别人的视频、和别人共创的视频，都读不出点赞数。
    loose = {wid: text for wid, wl, text in works
             if wl is not None and wid not in known and wid not in fresh and author_ep(text) and not names_other(text)
             and not is_extra(text) and not RANGE_RE.search(text) and not any(mentions(text, x) for x in others)}
    older = []
    added = []
    guessed, missing = set(), []
    finale = None
    for k in sorted(set(fresh) - known, key=int):
        text, date = fresh[k], vid_date(k)
        url = f"https://www.douyin.com/video/{k}"
        head = text.split("#")[0]
        top = max((e["ep"] for e in d.get("episodes", [])), default=0)
        # 剧名后面只写着「7-9」、没有别的集数，而这几集库里都有：是连看版（《The Sixth Man》因此多过一集）
        span = re.search(r"(?<![\d.:：-])(\d{1,3})\s*[-—–~～]\s*(\d{1,3})(?=\s*[，,。]|\s|$)", head) if mentions(head, d) and not numbers_in(text) else None
        side = bool(is_extra(text) or RANGE_RE.search(text) or (span and int(span.group(1)) < int(span.group(2)) <= top))  # 连看版、番外、预告
        want, nums = author_ep(text), numbers_in(text)
        if len(nums) > 1:  # 写了两个集数：其中正好有接下来该出的那一集，就认它
            want = next((n for n in sorted(nums) if n + shift == top + 1), want)
        bare = clean_title(text, d, 0)
        redo = bool(REDO_RE.search(head))
        twins = [e for e in d.get("episodes", []) if alike(e.get("title") or "", bare)]  # 库里标题一样的集
        ours = mentions(head, d) or not names_other(text)

        # （一）合集里原来那条没了、多出来的这条集数和它一样：库里那一集换了视频
        old = None
        if k in in_col and few_lost and not side:
            if want and len(nums) <= 1:  # 集数要和前后几集对得上才算（见 around）
                match = [o for o in lost.values() if around(o["ep"]) == {o["ep"] - want}]
                old = match[0] if len(match) == 1 else None
            elif not want and len(twins) == 1 and lost.get(twins[0]["ep"]) is twins[0]:  # 没写集数，但和合集里没了的那一集同名
                old = twins[0]
        if old and int(k) > int(vid(old["url"])) and ours:
            recent = old["ep"] > top0 - 3  # 只自动处理最近的几集；更早的拿不准
            # 「不在合集里」不等于「删了」：作者主页上原来那条还在的话，两条都活着，哪条算数要人来定
            if recent and swapped < 2 and vid(old["url"]) not in work_ids:
                for row in d.get("log", []):
                    if row.get("source") == old["url"]:
                        row["source"] = url
                old.update(url=url, date=date)
                old.pop("likes", None)  # 旧视频的点赞数不能留给新视频
                if k in likes_now:
                    old["likes"] = likes_now[k]
                del lost[old["ep"]]
                if want:
                    no_of[old["ep"]] = want
                swapped += 1
                fixed.append(f"《{d['title']}》第 {old['ep']} 集换成了作者重新发的那条（{date} 发的）："
                             "原来那条在合集和作者主页上都找不到了，合集里多了一条集数相同的新视频")
                continue
            if recent or redo or alike(old.get("title") or "", bare):
                if once(k):
                    still = "作者主页上原来那条还在，" if vid(old["url"]) in work_ids else ""
                    fixed.append(f"《{d['title']}》第 {old['ep']} 集原来的视频不在合集里了，合集里多了一条集数相同的新视频（{date} 发的），"
                                 f"可能是重发。{still}没有自动换，请你看一眼：{url}")
                older.append((date, f"（可能是第 {old['ep']} 集重发的）" + text[:50], url))
                continue
            # 很早以前的一集，除了集数一样没有别的迹象：也可能是新一季又从第一集数起，交给下面的规矩判断

        # （二）发得比库里最新的那条视频还早的
        if (int(k) <= newest) if newest else (date <= latest_known):
            if want and k in in_col and not side and ours:
                # 发在库里挨着的两集中间，作者写的集数又正好是这两集之间缺的那个：多半是以前漏掉的一集
                by_id = sorted((int(vid(e["url"])), e["ep"]) for e in d["episodes"] if vid(e.get("url", "")))
                before = max((x for x in by_id if x[0] < int(k)), default=None)
                after = min((x for x in by_id if x[0] > int(k)), default=None)
                if (before and after and after[1] == before[1] + 1 and no_of.get(before[1]) == want - 1
                        and no_of.get(after[1]) == want + 1 and once("hole:" + k)):
                    look.append(f"《{d['title']}》合集里有一条作者写着第 {want} 集的视频（{date} 发的），正好发在库里第 {before[1]} 集和第 {after[1]} 集中间，"
                                f"库里没有这一集，像是以前漏掉了。助手不会自己改已经排好的集数，请把这句话告诉 Claude 来补：{url}")
            older.append((date, text[:50], url))
            continue
        if side:
            title = clean_title(text, d, 0)
            d.setdefault("extras", []).append({"title": title if title != "第 0 集" else "番外", "url": url})
            notes["extras"].append(f"《{d['title']}》多了一条连看版/番外：{text[:40]}")
            continue

        # （三）集数和最近的某一集一样，又有别的迹象说明是同一集（作者说了是重发、标题一样、或者除了集数什么都没写）：
        # 是那一集的另一个版本（合规版、修改版……），不是新的一集。链接换不换要人来定。
        same = [e for e in d.get("episodes", []) if want and e["ep"] > top0 - 3 and vid(e.get("url", "")) != k
                and (no_of[e["ep"]] == want if e["ep"] in no_of else e["ep"] == want + shift)]
        if same and ours and (redo or bare == "第 0 集" or alike(same[0].get("title") or "", bare)):
            if once(k):
                fixed.append(f"《{d['title']}》多了一条和第 {same[0]['ep']} 集集数相同的视频（{date} 发的），像是同一集的另一个版本，"
                             f"没有当成新的一集，网站上的链接也没换。请你看一眼：{url}")
            older.append((date, f"（和第 {same[0]['ep']} 集集数相同，像是另一个版本）" + text[:50], url))
            continue
        # 没有合集的剧，第二季又从 1 数起、或者写「第九案」「|08」的，上面都认不出集数。库里最新那一集的编号写法和它一样、
        # 季也一样、它又正好是下一个，就接着往下排。对不上的照旧不加。
        follows = False
        if not in_col and not (want and want > top) and mentions(head, d) and k in likes_now:
            last_ep = max(d.get("episodes", []), key=lambda e: e["ep"], default={})
            mine_no, last_no = local_no(text), local_no(seen_text.get(vid(last_ep.get("url", "")), ""))
            follows = bool(mine_no and last_no and mine_no[1:] == (last_no[1], last_no[2] + 1)
                           and (mine_no[0] == last_no[0] or not mine_no[0] or not last_no[0]))  # 有时写「第二季」有时不写，都写了就得一样
            if mine_no and not follows and not redo and not twins and once("lost-count:" + k):
                look.append(f"《{d['title']}》有一条写着剧名和编号的新视频没有自动加（{date} 发的），不确定该排第几集，请你看一眼：{url}")
        if k not in in_col and not (want and want > top) and not follows:
            older.append((date, "（可能是重发或番外）" + text[:50], url))  # 合集外的作品要写明集数，而且比库里的大
            continue
        if not mentions(head, d) and not (k in in_col and want and want > top):  # 合集里常混进别的片子、请假通知
            older.append((date, "（没写剧名，不确定是不是正片）" + text[:50], url))
            continue
        # 和已有的一集同名，多半是重发。但那一集自己写的集数明明和这条不一样的不算：一个故事分几集讲，几集就是同一个标题。
        if twins and not (want and all(no_of.get(e["ep"]) not in (None, want) for e in twins)):
            older.append((date, "（和已有的一集同名，多半是重发）" + text[:50], url))
            continue
        ep = want if want and want > top else top + 1
        if want and not follows:
            shift = ep - want
            no_of[ep] = want
        if top and ep > top + 1:  # 集数跳了：缺的那几集也许就在主页上，只是作者没写剧名
            after = max((int(vid(e.get("url", "")) or 0) for e in d["episodes"] if e["ep"] == top), default=0)
            for n in range(top + 1, ep):
                found = [w for w, t in loose.items() if author_ep(t) == n and after < int(w) < int(k)] if after else []
                if len(found) != 1:  # 没有，或者有好几个拿不准：空着，报告里说一声
                    missing.append(n)
                    continue
                w = found[0]
                after = int(w)
                filler = {"ep": n, "title": episode_title(loose.pop(w), d, n), "url": f"https://www.douyin.com/video/{w}", "date": vid_date(w)}
                if w in likes_now:
                    filler["likes"] = likes_now[w]
                d["episodes"].append(filler)
                added.append(filler)
                guessed.add(n)
                no_of[n] = n - shift
        item = {"ep": ep, "title": episode_title(text, d, ep), "url": url, "date": date}
        if follows:  # 标题也跟着上一集的样子：第二季EP06 → 第二季EP07；「原创悬疑AI 第九案：……」从「第九案」写起
            was = re.fullmatch(r"(.*?)(\d+)", last_ep.get("title") or "")
            part = re.search(r"第\s*[\d零一二三四五六七八九十百]+\s*[案话回].*", item["title"])
            if part:
                item["title"] = part.group(0)
            elif was and int(was.group(2)) == last_no[2]:
                item["title"] = f"{was.group(1)}{mine_no[2]:0{len(was.group(2))}d}"
        if k in likes_now:
            item["likes"] = likes_now[k]
        d.setdefault("episodes", []).append(item)
        added.append(item)
        end = END_RE.search(head)
        if end:
            finale = (item, end.group(0))
    if older:
        notes["older"].append((d["title"], older))
    if lost and not out.get("colGone"):
        gone = sorted(lost)
        notes.setdefault("lost", []).append(f"《{d['title']}》第 {'、'.join(map(str, gone[:12]))} 集" + (f" 等 {len(gone)} 集" if len(gone) > 12 else ""))
    if not in_col and not out.get("colGone"):
        # 没有合集的剧，只能从主页上看：前后的作品都在、偏偏少了这一集，它的链接就可能打不开了。
        # 也可能是作者暂时隐藏、过几天又放出来，所以只在报告里列一下，不动数据，也不当成「换了视频」。
        shown = [int(vid(w["href"])) for w in prof.get("works", [])
                 if vid(w["href"]) and parse_work(w["text"])[0] is not None and not w["text"].startswith("置顶")]
        away = sorted(e["ep"] for e in d.get("episodes", []) if (k := vid(e.get("url", ""))) and k not in work_ids
                      and shown and min(shown) < int(k) < max(shown))
        if away:
            notes.setdefault("lost", []).append(f"《{d['title']}》第 {'、'.join(map(str, away[:12]))} 集" + (f" 等 {len(away)} 集" if len(away) > 12 else "")
                                                + "（没有合集，作者主页上没看到：可能删了、链接打不开，也可能只是暂时隐藏）")
    # 库里中间空着几集，而作者正好在那段时间发过几条带剧名、没写集数的：每次都提醒，直到有人补上
    rows = sorted((e for e in d.get("episodes", []) if vid(e.get("url", ""))), key=lambda e: e["ep"])
    have = {vid(x.get("url", "")) for x in [*d.get("episodes", []), *d.get("extras", [])]}
    nums_have = {e["ep"] for e in d.get("episodes", [])}
    for one, two in zip(rows, rows[1:]):
        hole = [n for n in range(one["ep"] + 1, two["ep"]) if n not in nums_have]
        between = [wid for wid, wl, text in works if hole and wl is not None and wid not in have
                   and int(vid(one["url"])) < int(wid) < int(vid(two["url"])) and mentions(text, d) and not author_ep(text)
                   and not is_extra(text) and not RANGE_RE.search(text)]
        if between:
            look.append(f"《{d['title']}》网站上缺第 {hole[0]}" + (f"–{hole[-1]}" if len(hole) > 1 else "") + f" 集，作者那段时间正好发过 {len(between)} 条没写集数的视频，"
                        "多半就是它们。请把这句话告诉 Claude 来补")
    if added:
        d["episodes"].sort(key=lambda e: e["ep"])
        last = max(added, key=lambda e: e["ep"])
        d.setdefault("log", []).append({"date": last["date"], "ep": last["ep"], "note": "", "source": last["url"]})
        d["log"].sort(key=lambda e: (e["date"], e.get("ep") or 0))
        added.sort(key=lambda e: e["ep"])
        line = f"《{d['title']}》新增 " + "、".join(
            f"第 {e['ep']} 集「{e['title']}」（{e['date']}" + ("，作者没写剧名，是按集数和发布时间认的" if e["ep"] in guessed else "") + "）" for e in added)
        if missing:
            line += (f"。中间没有第 {'、'.join(map(str, missing))} 集：助手没认出是哪一条"
                     "（可能作者没写剧名、写法不一样，或者那几集不在主页上），请你看一眼")
        if d["status"] in ("已完结", "久未更新"):
            line += f"。原来标的是「{d['status']}」，已改回「连载中」，详情页里「更新节奏」那句话请你看一眼要不要改"
            d["status"] = "连载中"
        notes["new_eps"].append(line)
        if finale:
            look.append(f"《{d['title']}》新出的第 {finale[0]['ep']} 集写着「{finale[1]}」，可能整部剧完结了（也可能只是一季的结尾）。"
                        f"「已完结」要作者明说才标，助手不会自己改，请你看一眼：{finale[0]['url']}")
    liked = [e["likes"] for e in d.get("episodes", []) if e.get("likes")]
    if liked:
        heat["topLikes"] = max(liked)
    if read_any or likes_now:
        heat["asOf"] = today

    # 3. 超过 60 天没更新的，标成「久未更新」（不碰「已完结」）。
    # 「没更新」看的是作者那边：合集里又添了视频、或者主页上新发了写着这部剧名字的视频，就说明还在更新——
    # 哪怕那几条没能自动认成正片加进来（比如作者没写集数）。不然作者明明天天在发，网站上却写着「久未更新」。
    # 不算数的：只在 # 话题里带了一下剧名的（给别的作品打广告也会带）、连看版和预告、库里早就有的视频。
    dates = [e["date"] for e in d.get("episodes", []) if e.get("date")]
    if dates and d["status"] != "已完结":
        last_ep = max(dates)
        alive = max([last_ep] + [vid_date(k) for k, t in fresh.items()
                                 if k not in known and vid_date(k) <= today and not is_extra(t) and not RANGE_RE.search(t)
                                 and (k in in_col or mentions(t.split("#")[0], d))])
        gap = (dt.date.fromisoformat(today) - dt.date.fromisoformat(alive)).days
        new = "久未更新" if gap > STALE_DAYS else "连载中"
        if new != d["status"]:
            if new == "久未更新":
                why = f"最后一集是 {last_ep}" + (f"，作者最后一次发这部剧的视频是 {alive}" if alive != last_ep else "") + f"，{gap} 天前"
            elif alive == last_ep:
                why = f"最后一集是 {last_ep}，{gap} 天前"
            else:
                why = f"作者 {alive} 还在发这部剧的视频，只是没有自动加进来，列在报告最下面的「没有自动加的视频」里"
            notes["status"].append(f"《{d['title']}》{d['status']} → {new}（{why}）")
            d["status"] = new


def other_collections(db: dict, outs: dict, state: dict, notes: dict) -> None:
    """作者主页上、库里没有的合集：可能是续集，也可能是新剧。
    某个作者第一次被检查时，他已有的合集只记下来当底子；之后再多出来的才算「新开的」。"""
    in_lib = {col_id(d.get("url", "")) for d in db["dramas"]} - {""}
    seen_cols = state.setdefault("cols", {})
    seen_profiles = state.setdefault("profiles", {})
    today = dt.date.today().isoformat()
    done = set()
    for d in db["dramas"]:
        prof = (outs.get(d["id"]) or {}).get("profile")
        if not prof:
            continue
        key = ((d.get("account") or {}).get("url") or "").split("?")[0]
        if not key:
            continue
        baseline = seen_profiles.get(key, today) == today
        seen_profiles.setdefault(key, today)
        for c in prof.get("cols", []):
            cid = col_id(c["href"])
            if not cid or cid in in_lib or cid in done:
                continue
            done.add(cid)
            row = (d["account"].get("name") or d["title"], c["text"], f"https://www.douyin.com/collection/{cid}")
            (notes["cols_old"] if (cid in seen_cols or baseline) else notes["cols_new"]).append(row)
            seen_cols.setdefault(cid, {"first": today, "text": c["text"]})


def flat(text: str) -> str:
    return re.sub(r"[\W_]", "", text or "").lower()


def rejected_titles() -> set[str]:
    """以前看过、决定不收的剧（只存在维护者电脑上，没有这个文件就当没有）。"""
    rows = read_json(ROOT / "_progress" / "parked.json")
    names = {flat(re.sub(r"（.*?）", "", r.get("title", ""))) for r in rows.values() if isinstance(r, dict)}
    return {n for n in names if len(n) >= 2}


def find_candidates(db: dict, archive: dict, work: Path, state: dict, today: str) -> list[dict]:
    """从搜索结果里挑出库里没有的、点赞过 10 万的，每个作者只留最火的一条。"""
    names = set()
    for d in db["dramas"] + archive["dramas"]:
        names.update(filter(None, [(d.get("account") or {}).get("name"), *d.get("creators", [])]))
    no = rejected_titles()
    seen = state.setdefault("checked", {})
    best: dict[str, dict] = {}
    for f in sorted((work / "search").glob("*.json")):
        for v in read_json(f).get("vids") or []:
            m = re.match(r"^(?:合集\s+)?(?:\d+:\d+(?::\d+)?\s+)?([\d.]+[万亿]?)\s+(.*?)\s*@(\S+)\s+\S+$", v["text"])
            if not m or not vid(v["href"]):
                continue
            likes, text, author = num(m.group(1)), m.group(2), m.group(3)
            if likes is None or likes < HOT_LIKES or author in names:
                continue
            if any(mentions(text, d) for d in db["dramas"] + archive["dramas"]):
                continue
            if any(n in flat(text) for n in no):
                continue
            last = seen.get(author)  # 看过没通过的，30 天后再看一次
            if last and last != today and (dt.date.fromisoformat(today) - dt.date.fromisoformat(last)).days < 30:
                continue
            if author not in best or likes > best[author]["likes"]:
                best[author] = {"id": vid(v["href"]), "video": v["href"], "text": text, "author": author, "likes": likes}
    return sorted(best.values(), key=lambda c: -c["likes"])[:MAX_CANDS]


def judge(c: dict, out: dict, bar: float, today: str) -> dict:
    """按收录规矩核对一部新剧。why 为空就是通过。"""
    prof = out.get("profile") or {}
    col = out.get("col") or {}
    quoted = re.search(r"《([^》]{1,30})》", c["text"])
    title = col.get("name") or (quoted.group(1) if quoted else "")
    r = {"title": title, "author": c["author"], "url": col.get("href") or c["video"], "profile": out.get("profileUrl", ""),
         "eps": 0, "score": 0, "why": ""}
    if out.get("colGone"):
        r["url"], r["why"] = c["video"], "它的合集在抖音上打不开了"  # 给人看的链接不能是那个打不开的合集
        return r
    if not title:
        r["why"] = "没认出剧名，可能不是连续剧"
        return r
    likes_by_work = {}
    for w in prof.get("works", []):
        n, text = parse_work(w["text"])
        likes_by_work[vid(w["href"])] = (n, text)
    eps: dict[int, dict] = {}
    if out.get("eps"):
        for e in out["eps"]:
            n = num(e.get("extra", ""))
            if n is None:
                n = likes_by_work.get(vid(e["href"]), (None, ""))[0]
            if not is_extra(e["title"]):
                eps[e["n"]] = {"ep": e["n"], "likes": n, "date": vid_date(vid(e["href"]))}
        # 合集里夹着的花絮会占掉编号，按先后重新排；作者写明的集数另外查缺
        said = {author_ep(e["title"]) for e in out["eps"]} - {None}
        eps = {i: {**eps[k], "ep": i} for i, k in enumerate(sorted(eps), 1)}
    else:
        for k, (n, text) in likes_by_work.items():
            ep = author_ep(text)
            if ep and flat(title) in flat(text) and not is_extra(text):
                eps.setdefault(ep, {"ep": ep, "likes": n, "date": vid_date(k)})
        said = set(eps)
    rows = [eps[k] for k in sorted(eps)]
    d = {"episodes": rows, "heat": {"asOf": today}}
    r["eps"], r["score"] = len(rows), library.score(d)[0]
    missing = sorted(set(range(1, max(said) + 1)) - said) if said else []
    likes = library.settled_likes(d)
    bad = BAD_RE.search(" ".join([c["text"], title, prof.get("head", ""), *(e.get("title", "") for e in out.get("eps") or [])]))
    if len(rows) < 2:
        r["why"] = "还不到 2 集"
    elif bad:
        r["why"] = f"疑似二创或引流（写了「{bad.group(0)}」）"
    elif missing:
        r["why"] = "缺第 " + "、".join(map(str, missing[:6])) + " 集"
    elif any(e["likes"] is None for e in rows):
        r["why"] = "有几集没读到点赞"
    elif library.statistics.median(likes[1:]) < WEAK:
        r["why"] = "只有第一集火"
    elif library.statistics.median(likes[-3:]) <= WEAK:
        r["why"] = "最近几集不行了"
    elif r["score"] <= bar:
        r["why"] = f"普通一集 {show(round(r['score']))} 赞，没超过最后一名"
    return r


def write_report(path: Path, today: str, notes: dict, summary: list[str]) -> None:
    e = html.escape

    def ul(items):
        return "<ul>" + "".join(f"<li>{e(x)}</li>" for x in items) + "</ul>" if items else "<p class=m>没有。</p>"

    def links(rows, fmt):
        return "<ul>" + "".join(fmt(r) for r in rows) + "</ul>" if rows else "<p class=m>没有。</p>"

    body = [f"<h1>剧探更新助手 · {e(today)}</h1>", "<div class=box>" + ul(summary) + "</div>"]
    if notes.get("handed"):
        body.append("<div class='box warn'><b>浏览器里「剧探 更新助手」这个任务在你手上，助手没有动它。</b><br>"
                    "如果是抖音的验证在等你：请到 Ego 浏览器里通过它，然后双击一次「更新助手.bat」，助手会把任务接回来，从停下的地方接着读。"
                    "<br><span class=m>没人在电脑前的时候（定时更新），助手不会自己把交到你手上的任务拿回去。</span></div>")
    elif notes["blocked"]:
        body.append(f"<div class='box warn'><b>抖音弹出了验证，助手停下了。</b><br>请到 Ego 浏览器里手动通过验证，然后再双击一次「更新助手.bat」，会从停下的地方接着读。<br><span class=m>停在：{e(notes['blocked'])}</span></div>")
    body += ["<h2>可以进来的新剧（数据比最后一名好，等你点头）</h2>",
             links(notes["cand_ok"], lambda r: f"<li><b>《{e(r['title'])}》</b> {e(r['author'])} · {r['eps']} 集 · 普通一集 {e(show(round(r['score'])))} 赞：<a href='{e(r['url'])}' target=_blank rel=noopener>去抖音看</a></li>"),
             f"<p class=m>现在的最后一名是{e(notes['bar'])}。想收哪几部，把剧名告诉 Claude，它会看画面、写简介再加进来，同时顶掉最后一名。</p>",
             "<h2>名次变动（已自动处理）</h2>", ul(notes["swap"]),
             "<h2>合集链接失效的剧</h2>", ul(notes["gone"]),
             "<h2>新出的集（已自动加进网站）</h2>", ul(notes["new_eps"]),
             "<h2>重发、换了视频的集</h2>", ul(notes.get("fixed", [])),
             "<h2>请你看一眼</h2>", ul(notes.get("look", [])),
             "<h2>新的连看版、番外（已自动加进网站）</h2>", ul(notes["extras"]),
             "<h2>状态变化</h2>", ul(notes["status"]),
             "<h2>作者新开的合集（可能是续集或新剧，没有自动收）</h2>",
             links(notes["cols_new"], lambda r: f"<li><b>{e(r[0])}</b>：<a href='{e(r[2])}' target=_blank rel=noopener>{e(r[1])}</a></li>"),
             "<h2>播放量变化</h2>", ul(notes["heat"]),
             "<details><summary>其他（一般不用看）</summary>",
             "<h3>没读成的剧</h3>", ul(notes["errors"]),
             "<h3>库里的视频现在不在合集里、或者主页上没看到的集（不在合集里的，多半是作者整理过合集，链接一般还能打开）</h3>", ul(notes.get("lost", [])),
             "<h3>合集或主页里有、但没有自动加的视频（发得比库里最新一集早，或者拿不准）</h3>",
             "".join(f"<p><b>{e(t)}</b></p>" + links(rows, lambda r: f"<li>{e(r[0])} <a href='{e(r[2])}' target=_blank rel=noopener>{e(r[1]) or '（没有文字）'}</a></li>") for t, rows in notes["older"]) or "<p class=m>没有。</p>",
             "<h3>以前就出现过的其他合集</h3>",
             links(notes["cols_old"], lambda r: f"<li>{e(r[0])}：<a href='{e(r[2])}' target=_blank rel=noopener>{e(r[1])}</a></li>"),
             "<h3>搜到但没通过的新剧</h3>",
             links(notes["cand_no"], lambda r: f"<li>《{e(r['title'] or '？')}》{e(r['author'])}：{e(r['why'])} <a href='{e(r['url'])}' target=_blank rel=noopener>看看</a></li>"),
             "</details>"]
    css = ("body{font:16px/1.7 -apple-system,'PingFang SC','Microsoft YaHei',sans-serif;max-width:860px;margin:32px auto;padding:0 20px;color:#1d1d1f;background:#f5f5f7}"
           "h1{font-size:26px}h2{font-size:19px;margin-top:28px}h3{font-size:16px}.box{background:#fff;border-radius:14px;padding:6px 18px}"
           ".warn{background:#fff4e5;padding:14px 18px;margin-top:14px}.m{color:#6e6e73}a{color:#06c}li{margin:4px 0}details{margin-top:28px}"
           "@media(prefers-color-scheme:dark){body{background:#000;color:#f5f5f7}.box{background:#1c1c1e}.warn{background:#3a2a10}a{color:#2997ff}.m{color:#98989d}}")
    path.write_text(f"<!doctype html><html lang=zh-CN><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>剧探更新助手 {e(today)}</title><style>{css}</style>{''.join(body)}</html>", encoding="utf-8")


def data_files() -> list[str]:
    """助手自己会改的那两个数据文件。提交、查看改动都只认它们，data/ 里别的文件不碰。"""
    return [f"data/{name}" for name in ("dramas.json", "archive.json") if (ROOT / "data" / name).exists()]


def publish(today: str) -> tuple[str, str]:
    """把数据的改动提交并推送到 GitHub。推上去之后 GitHub 会自动重新发布网站，所有人刷新就能看到。
    只提交 data/ 里那两个数据文件，别的改动不碰。返回（结果代号，给人看的话）：
    pushed 推上去了 / same 没有要推的 / local 没接 GitHub / commit-failed / push-failed。"""
    git = shutil.which("git")
    if not (ROOT / ".git").exists() or not git:
        return "local", "这个文件夹还没有接到 GitHub，所以这次只更新了你电脑上的这份"

    def run(*a: str, timeout: int = 60) -> tuple[int, str]:
        code, text = runlock.call([git, "-C", str(ROOT), *a], timeout)
        return (124, "等了太久没有回应") if code is None else (code, text.strip())

    # 网站是从 GitHub 的 main 这条线发布的。这个文件夹要是切到了别的线上（比如有人正在这里试改动），
    # 提交和推送都会落在那条线上：网站不会更新，那条线上还没做完的改动反倒被带了上去。所以先看清楚再动手。
    code, up = run("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    if code != 0 or up != "origin/main":
        return "push-failed", ("改动已经保存在你电脑上，但没有发布：这个文件夹现在不在发布网站用的那条线（main）上"
                               f"（现在跟的是「{up.splitlines()[-1][:60] if code == 0 and up else '没有对应的线'}」）。请把这句话告诉 Claude。")
    for attempt in range(3):  # 别的程序（编辑器、另一条 git 命令）正占着的时候会失败，等一下再试
        code, text = run("add", "--", *data_files())
        if code == 0:
            break
        time.sleep(1)
    else:
        hint = "如果下次还是这样，请把这句话告诉 Claude。" if "index.lock" in text else ""  # 多半是别的 git 程序中途断了留下的
        return "commit-failed", f"改动已经保存在你电脑上，但提交时出错了，没有发布。{hint}（{(text.splitlines() or [''])[0][:200]}）"
    if run("diff", "--cached", "--quiet", "--", *data_files())[0] != 0:
        code, text = run("commit", "-m", f"更新助手：{today} 的数据更新", "--", *data_files())
        if code != 0:
            return "commit-failed", "改动已经保存在你电脑上，但提交时出错了，没有发布：" + text[-200:]
    code, text = run("rev-list", "--count", "@{u}..HEAD")
    if code == 0 and text.split()[-1:] == ["0"]:
        return "same", "数据和网上的一样，不需要发布"
    code, text = run("push", timeout=180)
    if code != 0:
        if re.search(r"rejected|fetch first|non-fast-forward", text):
            return "push-failed", ("改动已经保存在你电脑上，但没有发布：GitHub 上有这台电脑上没有的新改动（多半是在网页上改过，或者合并了别人的修改），"
                                   "两边要先合到一起。请把这句话告诉 Claude，让它来合并。")
        return "push-failed", "改动已经保存在你电脑上，但推送到 GitHub 没成功（多半是网络问题）。下次运行助手会一起推上去：" + text[-200:]
    return "pushed", "已发布到 GitHub。大约一两分钟后，所有人打开网站都能看到新内容"


def foreign_edits(state: dict, prints: list[str]) -> bool:
    """data/ 里是不是有别人改到一半、还没提交的改动（不是助手自己上次存的）。
    助手每次存完数据都记下当时的指纹（state["savedPrint"]）：有没提交的改动、指纹又对不上，就是别人改的。"""
    git = shutil.which("git")
    if not (ROOT / ".git").exists() or not git:
        return False
    code, text = runlock.call([git, "-C", str(ROOT), "status", "--porcelain", "--", "data/dramas.json", "data/archive.json"], 60)
    return code == 0 and bool(text.strip()) and state.get("savedPrint") != prints


def rebuild() -> None:
    """数据存好以后，重新生成订阅用的 feed.xml（顺带再检查一遍数据）。"""
    subprocess.run([sys.executable, str(Path(__file__).with_name("build.py"))], check=False, stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=runlock.NO_WINDOW)


def fingerprint(*paths: Path) -> list[str]:
    """数据文件现在的内容指纹。保存前再比一次，就知道读页面的这半个小时里有没有别人改过它。"""
    return [hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else "" for p in paths]


def write_result(base: Path, rec: dict) -> None:
    """记下这次运行的结果，定时更新靠它判断「上次成功是什么时候」。写不成也不影响这次更新。"""
    f = base / "last-run.json"
    old = read_json(f)
    old["last"] = rec
    if rec["ok"]:
        old["lastFullSuccess"] = rec["finished"]
        old["lastFullSuccessStarted"] = rec["started"]  # 72 小时从开始的时候算起，不然每一轮都会往后拖半个多小时
    try:
        runlock.write_json(f, old)
    except OSError:
        pass


def read_plan(f: Path) -> list[str]:
    """今天的名单（一串剧的 id）。没有、写坏了，都当成还没定。"""
    try:
        ids = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [x for x in ids if isinstance(x, str)] if isinstance(ids, list) else []


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description="剧探更新助手")
    p.add_argument("--only", default="")
    p.add_argument("--no-find-new", action="store_true")
    p.add_argument("--all", action="store_true")
    p.add_argument("--no-browser", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--no-open", action="store_true")
    p.add_argument("--no-publish", action="store_true")
    p.add_argument("--unattended", action="store_true", help=argparse.SUPPRESS)  # 定时更新用：没人在电脑前
    p.add_argument("--data", default=str(build.DATA), help=argparse.SUPPRESS)  # 测试用
    args = p.parse_args()
    os.environ.setdefault("NoDefaultCurrentDirectoryInExePath", "1")  # 找 git、ego-browser 时只在 PATH 里找，不在项目文件夹里找
    started = dt.datetime.now(dt.timezone.utc)
    lock = runlock.hold(ROOT / "_update" / "run.lock")
    if lock is None:
        print("另一个更新正在运行（可能是定时更新刚好在跑）。等它跑完再试，一般半个多小时。")
        return 3

    data_path = Path(args.data)
    today = dt.datetime.now(TZ).date().isoformat()
    base = ROOT / "_update"
    work = base / today
    work.mkdir(parents=True, exist_ok=True)
    archive_path = data_path.with_name("archive.json")
    seen = fingerprint(data_path, archive_path)
    db = json.loads(data_path.read_text(encoding="utf-8"))
    archive = library.load_archive(archive_path)
    before = json.dumps([db, archive], ensure_ascii=False, sort_keys=True)  # 最后比一比，数据到底变没变
    both = [d["title"] for d in archive["dramas"] if d["id"] in {x["id"] for x in db["dramas"]}]  # 正常不会有：上次存到一半断了才会
    only = {x for x in args.only.split(",") if x}
    pool = db["dramas"] + archive["dramas"]
    state_file = base / "state.json"
    state = read_json(state_file)  # 助手自己的小本子：搜到哪个词了、哪些作者看过了、哪部剧连着几次没读成……
    if not state and state_file.exists() and state_file.stat().st_size > 2:  # 写坏了：挪到一边留着，从头记
        try:
            os.replace(state_file, state_file.with_name("state.json.bad"))
        except OSError:
            pass
    tried = state.setdefault("tried", {})  # 每部剧：上次去读是哪天（day）、连着几次没读成（fails）、最后一次为什么（why）

    def last_look(d: dict) -> str:
        # 轮着看的时候谁排前面：上次看得最早的。偶尔一次没读成的，下次还排在前面，马上重读；连着没读成的
        # （它自己的页面有毛病，要人来修）那几次也算看过——不然它们每次都排在最前面，把轮换的名额占住，别的剧永远轮不到。
        rec = tried.get(d["id"]) or {}
        return max((d.get("heat") or {}).get("asOf") or "", (rec.get("day") or "") if int(rec.get("fails") or 0) >= FAIL_LOUD else "")

    plan_file = work / "plan.json"
    oldest = lambda ds: sorted(ds, key=last_look)  # noqa: E731
    ids = [] if only or args.all else read_plan(plan_file)
    if only:
        targets = [d for d in pool if d["id"] in only]
    elif args.all:
        targets = list(db["dramas"])
    elif ids:  # 今天停过一次，接着同一份名单读
        targets = [d for d in pool if d["id"] in set(ids)]
    else:
        order = library.ranked(db["dramas"])
        targets = order[-TAIL:] + oldest(order[:-TAIL])[:ROTATE] + oldest(archive["dramas"])[:ARCHIVED]
        runlock.write_json(plan_file, [d["id"] for d in targets], None)

    queries, q_start = [], 0
    if not args.no_find_new and not only:
        all_q = json.loads(Path(__file__).with_name("assistant_queries.json").read_text(encoding="utf-8"))
        # 每天换 5 个词，轮着搜；同一天再跑还是那 5 个。轮到下一组要等真的搜成过（见下面），
        # 不然浏览器没开的那几天会把轮到的词白白跳过去。
        again = state.get("queryDay") == today and isinstance(state.get("queryStart"), int)
        q_start = (state["queryStart"] if again else state.get("queryIndex", 0)) % len(all_q)
        queries = [all_q[(q_start + i) % len(all_q)] for i in range(min(5, len(all_q)))]

    notes = {k: [] for k in ("new_eps", "extras", "status", "heat", "older", "errors", "cols_new", "cols_old", "cand_ok", "cand_no", "swap", "gone",
                             "fixed", "look", "lost")}
    notes["blocked"] = notes["bar"] = ""
    notes["handed"] = False  # 浏览器里的任务在用户手上，助手没有动它
    notes["told"] = state.setdefault("told", {})  # 「请你看一眼」的提醒哪天说过：说过的不再每次都提

    def home(d: dict) -> str:
        return ((d.get("account") or {}).get("url") or "").split("?")[0]

    # shaky：上次就没读成的剧。它这次再读不成，不算进「连着几个页面都打不开」里——不然那几部坏掉的剧排在一起，
    # 每次都会让助手以为断网了，读到一半就停。
    jobs = {"dramas": [{"id": d["id"], "title": d["title"], "profile": home(d), "col": d["url"] if col_id(d.get("url", "")) else "",
                        **({"shaky": True} if (tried.get(d["id"]) or {}).get("fails") else {})} for d in targets if home(d)],
            "queries": queries}
    browser, problem, cands, saved, pub, moved = "ok", "", [], False, "", False
    take_back = not args.unattended
    # data/ 里有别人改到一半、还没提交的改动：没人在电脑前的时候不能碰——一发布，那些半截改动就上了网站。
    foreign = data_path == build.DATA and foreign_edits(state, seen)
    if foreign and args.unattended:
        note = ("data 文件夹里有还没提交的改动，不是助手自己存的（可能有人正在手动改数据）。没人在电脑前，助手这次什么都没读、什么都没改。"
                "那边改完提交以后，定时更新会自己接着来；着急的话双击一次「更新助手.bat」。")
        write_report(base / "report.html", today, notes, [note])
        print(note)
        write_result(base, {"started": started.isoformat(timespec="seconds"),
                            "finished": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                            "day": today, "ok": False, "blocked": False, "browser": "skipped", "wanted": len(jobs["dramas"]), "read": 0,
                            "saved": False, "published": "", "exit": 5, "note": note})
        lock.close()
        return 5
    if not args.no_browser:
        browser, problem = run_browser(work, jobs, finish=False, take_back=take_back)
    if any(not r.get("error") for r in (read_json(work / "search" / f"{i}.json") for i in range(1, len(queries) + 1)) if r):
        state["queryDay"], state["queryStart"], state["queryIndex"] = today, q_start, q_start + 5  # 今天这组搜成了
    if queries and (work / "search").exists():
        cands = find_candidates(db, archive, work, state, today)
    if not args.no_browser and browser == "ok":  # 核对搜到的新剧；都读完了，顺手把浏览器里的任务结束掉
        browser, problem = run_browser(work, {"cands": cands}, finish=True, take_back=take_back)
    if browser == "nobrowser":
        problem += "弄好以后不用管，定时更新一小时内会自己再试。" if args.unattended else "弄好以后再双击一次「更新助手.bat」。"
    if browser == "blocked":
        notes["blocked"], problem = problem or "（没记下停在哪一页）", ""
    elif browser == "user":
        notes["blocked"], notes["handed"], problem = "浏览器里「剧探 更新助手」这个任务在你手上，助手没有动它", True, ""

    outs = {}
    for d in targets:
        f = work / "out" / f"{d['id']}.json"
        if not f.exists():
            continue
        out = read_json(f) or {"id": d["id"], "error": "读到的内容没有存好，下次会重读"}
        outs[d["id"]] = out
        rec = tried.get(d["id"]) or {}
        if out.get("error"):
            notes["errors"].append(f"《{d['title']}》：{out['error']}")
            if rec.get("day") != today:  # 同一天重跑不重复记
                rec = {"day": today, "fails": int(rec.get("fails") or 0) + 1}
            tried[d["id"]] = dict(rec, why=str(out["error"])[:80])
            if tried[d["id"]].get("fails", 0) >= FAIL_LOUD:
                notes["look"].append(f"《{d['title']}》已经连着 {tried[d['id']]['fails']} 次更新都没读成（最后一次：{str(out['error'])[:60]}）。"
                                     "可能是作者的主页或合集变了，请把这句话告诉 Claude 看一下")
            continue
        tried[d["id"]] = {"day": today}
        if out.get("colGone"):
            notes["gone"].append(f"《{d['title']}》的合集在抖音上打不开了，网站上的链接要换（{d['url']}）")
        apply_one(d, out, today, notes, [x for x in pool if x is not d and home(x) == home(d)])
    other_collections(db, outs, state, notes)
    fresh = {i for i, o in outs.items() if not o.get("error")}
    changed = [i for i, o in outs.items() if o.get("layout")]
    if len(changed) >= 3:  # 页面都打开了，只是找不到合集自己的那一列：不是网络的事，是抖音改了页面
        problem = (f"抖音的合集页好像改版了：这次有 {len(changed)} 部剧的合集页上找不到合集自己的那一列（网络和登录都没问题）。"
                   "这要改助手读页面的办法，请把这句话告诉 Claude。" + problem)
    if not only:
        back, out_list = library.rebalance(db, archive, today, fresh)
        notes["swap"] += [f"《{d['title']}》数据涨回来了，重新上架" for d in back]
        notes["swap"] += [f"《{d['title']}》被顶掉，移到已下架（普通一集 {show(round(library.score(d)[0]))} 赞）" for d in out_list]
    last = library.ranked(db["dramas"])[:library.CAP][-1]
    bar = library.score(last)[0]
    notes["bar"] = f"《{last['title']}》，普通一集 {show(round(bar))} 赞"
    for c in cands:
        f = work / "cand" / f"{c['id']}.json"
        if not f.exists():
            continue
        out = read_json(f) or {"error": "读到的内容没有存好，下次会重读"}
        if out.get("error"):
            notes["errors"].append(f"新剧候选 {c['author']}：{out['error']}")
            continue
        r = judge(c, out, bar if len(db["dramas"]) >= library.CAP else 0, today)
        notes["cand_no" if r["why"] else "cand_ok"].append(r)
        if r["why"]:
            state["checked"][c["author"]] = today
    notes["cand_ok"].sort(key=lambda r: -r["score"])

    if fresh:  # 这次真的读到了东西，网站上的「资料更新于」才往前走
        db["updated"] = max(db.get("updated", ""), today)
    errors = build.check(db)
    if both:
        errors.append(f"《{'》《'.join(both[:3])}》同时在「在库」和「已下架」两份名单里（多半是上次存到一半断了），请把这句话告诉 Claude")
    summary = [f"检查了 {len(outs)} / {len(targets)} 部剧",
               f"新增 {len(notes['new_eps'])} 部剧的新集，{len(notes['status'])} 部状态有变化",
               f"核对了 {len(notes['cand_ok']) + len(notes['cand_no'])} 部搜到的新剧，{len(notes['cand_ok'])} 部可以进来（等你点头）",
               f"网站上现在 {len(db['dramas'])} 部，已下架 {len(archive['dramas'])} 部，最后一名是{notes['bar']}",
               f"作者新开的合集 {len(notes['cols_new'])} 个"]
    if queries and not args.no_browser and browser == "ok":
        found = [read_json(work / "search" / f"{i}.json") for i in range(1, len(queries) + 1)]
        if all(r.get("error") for r in found):
            summary.append(f"搜新剧的 {len(queries)} 个词这次都没搜成，别的都照常。下次还这样的话，请把这句话告诉 Claude")
    if problem:
        summary.append(problem)
    unsaved = False
    if errors:
        summary.append("数据检查没通过，这次没有保存任何改动：" + "；".join(errors[:5]))
    elif args.dry_run:
        summary.append("这次是试运行，没有改动网站数据")
    elif fingerprint(data_path, archive_path) != seen:
        moved = True
        summary.append("读页面的这段时间里，数据文件被别的程序改过（可能有人同时在手动改数据）。为了不盖掉那些改动，这次没有保存。"
                       "再运行一次就会在新的数据上接着更新，今天已经读过的页面不用重读。")
    else:
        if json.dumps([db, archive], ensure_ascii=False, sort_keys=True) == before:
            summary.append("这次没有读到新内容，网站数据没有变化")  # 没变就不存、不留备份，免得白白堆一堆一样的备份
        else:
            backup = base / "backup"
            backup.mkdir(exist_ok=True)
            stamp = dt.datetime.now(TZ).strftime("%Y%m%d-%H%M%S")
            shutil.copy(data_path, backup / f"dramas-{stamp}.json")
            old = archive_path.read_bytes() if archive_path.exists() else None
            if old is not None:
                shutil.copy(archive_path, backup / f"archive-{stamp}.json")
            try:
                if archive["dramas"] or old is not None:
                    library.save(archive_path, archive)
                library.save(data_path, db)
                summary.append(f"改动已保存。改之前的数据备份在 _update/backup/dramas-{stamp}.json")
                state["savedPrint"] = fingerprint(data_path, archive_path)  # 这是助手自己存的样子（见 foreign_edits）
            except OSError as e:  # 文件一直被别的程序占着。两份名单要么都换、要么都不换：只换了一份的话，刚换进换出的剧会丢
                unsaved = True
                if old is None:
                    archive_path.unlink(missing_ok=True)
                elif archive_path.read_bytes() != old:
                    library.put(archive_path, old)
                problem = f"数据文件正被别的程序占着，这次没有存进去，数据还是原来的样子。今天读过的页面不用重读，下次会接着存。（{str(e)[:120]}）"
                summary.append(problem)
        if foreign:  # 这次是在别人没提交的改动上跑的：不能把它记成「助手自己存的」
            state.pop("savedPrint", None)
        try:
            runlock.write_json(state_file, state)
        except OSError:
            pass
        saved = not unsaved
        if saved and data_path == build.DATA:
            rebuild()
            pub, text = ("skipped", "这次没有发布到 GitHub（用了 --no-publish）") if args.no_publish else publish(today)
            summary.append(text)

    report = base / "report.html"
    write_report(report, today, notes, summary)
    print("\n" + "\n".join("· " + s for s in summary))
    if notes["cand_ok"]:
        print("\n可以进来的新剧：")
        print("\n".join(f"  《{r['title']}》{r['author']}，{r['eps']} 集，普通一集 {show(round(r['score']))} 赞  {r['url']}" for r in notes["cand_ok"]))
    for key, title in (("swap", "名次变动"), ("gone", "合集链接失效"), ("new_eps", "新出的集"), ("fixed", "重发、换了视频的集"), ("look", "请你看一眼"), ("status", "状态变化")):
        if notes.get(key):
            print(f"\n{title}：")
            print("\n".join("  " + x for x in notes[key]))
    if notes["handed"]:
        print("\n★ 浏览器里「剧探 更新助手」这个任务在你手上，助手没有动它。"
              "如果是抖音的验证在等你：到 Ego 浏览器里通过它，然后双击一次「更新助手.bat」，助手会接着读。")
    elif notes["blocked"]:
        print("\n★ 抖音弹出了验证，助手停下了。请到 Ego 浏览器里手动通过，然后再双击一次「更新助手.bat」。")
    print(f"\n完整报告：{report}")
    wanted = len(jobs["dramas"])
    failed_publish = pub in ("commit-failed", "push-failed")
    # 算不算「完整地更新了一次」：正常的名单（不是 --only）、数据存好了、没被验证拦住、浏览器没出岔子、
    # 大部分剧读成了、该发布的也发布了。定时更新靠这个决定 72 小时从什么时候算起。
    # 上次就读不出来、这次还是读不出来的那几部不算在里面：它们坏了要人来修，不该让每一次更新都「不算数」。
    firm = wanted - sum(1 for j in jobs["dramas"] if j.get("shaky") and j["id"] not in fresh)
    enough = firm > 0 and len(fresh) >= GOOD_SHARE * firm and len(fresh) * 2 >= wanted
    ok = bool(not only and saved and not notes["blocked"] and not problem and pub in ("pushed", "same", "local") and enough)
    code = (2 if notes["blocked"] else 1 if errors else 5 if moved else 6 if browser == "nobrowser"
            else 4 if problem or failed_publish else 0)
    if data_path == build.DATA:
        if ok:
            note = "；".join(summary[:2])
        elif notes["handed"]:
            note = "浏览器里「剧探 更新助手」这个任务在你手上，定时更新不会自己把它拿回来。到 Ego 浏览器里把抖音的验证过掉，再双击一次「更新助手.bat」，就会接着读"
        elif notes["blocked"]:
            note = "抖音弹出了验证。请到 Ego 浏览器里手动通过，再双击一次「更新助手.bat」，会从停下的地方接着读（停在：" + notes["blocked"][:80] + "）"
        elif problem:
            note = problem
        elif errors or moved or failed_publish:
            note = summary[-1]
        elif not enough:
            note = f"要检查 {wanted} 部，只读成了 {len(fresh)} 部，这次不算一次完整的更新"
        else:
            note = "；".join(summary)
        write_result(base, {"started": started.isoformat(timespec="seconds"),
                            "finished": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                            "day": today, "ok": ok, "blocked": bool(notes["blocked"]), "browser": browser,
                            "wanted": wanted, "read": len(fresh), "saved": saved, "published": pub, "exit": code,
                            "note": note[:300]})
    if not args.no_open and hasattr(os, "startfile"):
        os.startfile(report)  # noqa: S606
    lock.close()
    return code


if __name__ == "__main__":
    sys.exit(main())
