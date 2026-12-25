"""摘录机械核对：逐字摘录是否在来源中按顺序、近距离、在词边界上出现。

只做机械比对。✓ 表示文字匹配，不表示来源可靠、支持主张或达到某个等级；"是否支持"仍由主持判断。
"""
import glob
import hashlib
import html
import http.client
import ipaddress
import json
import os
import re
import socket
import ssl
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zlib

from . import common
from .common import UsageError

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
MAX_RAW = 15 * 1024 * 1024
MAX_TEXT = 40 * 1024 * 1024
MAX_LOCAL = 20 * 1024 * 1024
TOTAL_TIMEOUT = 60
SOCKET_TIMEOUT = 20
GAP_MAX = 600
SHORT_GAP = 6
SHORT_PART = 4
SHORT_GAP_MAX = 80
SHINGLE = 10
ELLIPSIS_RE = re.compile(r"\[\s*(?:…|\.\.\.)\s*\]|…+|\.{3,}")
QUOTE_RE = re.compile(r'"([^"]{2,}?)"|“([^”]{2,}?)”|「([^」]{2,}?)」')
URL_RE = re.compile(r"https?://[^\s｜|<>()（）\[\]\"'“”「」；，。、：！？]+")
PATH_RE = re.compile(r"(/[^\s｜|`'\"“”<>()（）；，。、]+)")
REL_PATH_RE = re.compile(r"([\w.-]+(?:/[\w.-]+)+\.(?:md|txt|json|ya?ml|toml|py|js|ts|rs|html?))")
REF_RE = re.compile(rf"(?:同上|同|见)\s*[（(]?\s*({common.EID_RE})")
LEGACY_EXEMPT_RE = re.compile(r"^\s*(?:设计)?计算|^\s*无来源|^\s*假设")
EXEMPT_TYPES = ("计算-推导", "计算-数学", "实测", "假设", "无来源推理")
ARXIV_PDF_RE = re.compile(r"https?://arxiv\.org/pdf/([0-9]{4}\.[0-9]{4,5})(v\d+)?(\.pdf)?$")
MEMBER_DIRS = re.compile(r"^(?:r\d+|r\d+-input.*|cache|verify|judge-input|packs|tasks|deliverable)$")
NAT64 = ipaddress.ip_network("64:ff9b::/96")
CHAR_MAP = {"“": '"', "”": '"', "„": '"', "‟": '"', "″": '"', "‘": "'", "’": "'", "‚": "'", "′": "'",
            "—": "-", "–": "-", "‒": "-", "―": "-", "−": "-"}
INVISIBLE = "­​‌‍⁠﻿"


class FetchError(Exception):
    pass


# ---------- 归一化与匹配 ----------

def normalize(text, fold=False, demark=False):
    """去空白、统一引号破折号、NFKC；返回 (归一后文本, 每个字符在原文中的下标)。
    默认区分大小写、保留运算符和下划线；fold/demark 只用于给出 ≈ 提示。"""
    out, idx = [], []
    for i, ch in enumerate(text):
        for c in unicodedata.normalize("NFKC", ch):
            c = CHAR_MAP.get(c, c)
            if c.isspace() or c in INVISIBLE:
                continue
            if demark and c in "*_`#>":
                continue
            for cc in (c.casefold() if fold else c):
                out.append(cc)
                idx.append(i)
    return "".join(out), idx


class Page:
    def __init__(self, text, note="", lossy=False):
        self.text = text
        self.note = note
        self.lossy = lossy
        self.variants = {}

    def get(self, fold=False, demark=False):
        key = (fold, demark)
        if key not in self.variants:
            self.variants[key] = normalize(self.text, fold, demark)
        return self.variants[key]


def _asc(c):
    return c.isascii() and c.isalnum()


def _asc_at(text, i):
    if i < 0 or i >= len(text):
        return False
    c = unicodedata.normalize("NFKC", text[i])
    return bool(c) and _asc(c[0])


def _find(page, part, pos, fold, demark):
    """在归一后的原文里找片段，要求英文字母和数字落在词边界上（"30" 不能匹配 "300" 的前两位）。"""
    norm, idx = page.get(fold, demark)
    j = norm.find(part, pos)
    while j >= 0:
        a, b = idx[j], idx[j + len(part) - 1]
        ok = not (_asc(part[0]) and _asc_at(page.text, a - 1))
        ok = ok and not (_asc(part[-1]) and _asc_at(page.text, b + 1))
        if ok:
            return j
        j = norm.find(part, j + 1)
    return -1


def _ordered(parts, page, fold=False, demark=False, limit=200):
    """按顺序找出全部片段；在首片段的多个出现位置中选总跨度最小的一组。"""
    best, start, tries = None, 0, 0
    while tries < limit:
        first = _find(page, parts[0], start, fold, demark)
        if first < 0:
            break
        tries += 1
        spans, pos, ok = [(first, first + len(parts[0]))], first + len(parts[0]), True
        for part in parts[1:]:
            j = _find(page, part, pos, fold, demark)
            if j < 0:
                ok = False
                break
            spans.append((j, j + len(part)))
            pos = j + len(part)
        if not ok:
            break  # 后面的首片段位置更靠后，后续片段只会更找不到
        if best is None or spans[-1][1] - spans[0][0] < best[-1][1] - best[0][0]:
            best = spans
        start = first + 1
    return best


def _context(page, spans, fold, demark):
    _, idx = page.get(fold, demark)
    a, b = idx[spans[0][0]], idx[spans[-1][1] - 1] + 1
    snippet = page.text[max(0, a - 40):b + 40]
    snippet = re.sub(r"\s+", " ", snippet).strip().replace("|", "／")
    return snippet[:200]


def match_quote(quote, page):
    """返回 (标记, 说明, 命中上下文)。"""
    raw_parts = [p for p in ELLIPSIS_RE.split(quote) if p.strip()]
    if not raw_parts:
        return "!", "摘录为空", ""
    for fold, demark, label in ((False, False, ""), (True, False, "仅大小写不同"), (True, True, "去掉格式记号后一致")):
        parts = [p for p in (normalize(x, fold, demark)[0] for x in raw_parts) if p]
        if not parts:
            continue
        spans = _ordered(parts, page, fold, demark)
        if not spans:
            continue
        issues, notes, omitted = ([label] if label else []), [], 0
        if len(parts) == 1 and len(parts[0]) < SHORT_PART:
            issues.append("摘录过短，无法确认")
        for k in range(1, len(spans)):
            gap = spans[k][0] - spans[k - 1][1]
            omitted += gap
            if gap > GAP_MAX:
                issues.append(f"第 {k} 段后隔了 {gap} 字")
            elif 0 < gap <= SHORT_GAP:
                issues.append(f"第 {k} 处只省略了 {gap} 字：确认没有删掉否定词或限定词")
            elif min(len(parts[k]), len(parts[k - 1])) < SHORT_PART and gap > SHORT_GAP_MAX:
                issues.append(f"短片段与相邻片段隔了 {gap} 字")
        if len(spans) > 1 and omitted and not issues:
            notes.append(f"含省略（共省略约 {omitted} 字）")
        return ("≈" if issues else "✓"), "；".join(issues + notes), _context(page, spans, fold, demark)
    joined = "".join(normalize(p)[0] for p in raw_parts)
    page_norm, _ = page.get()
    if len(joined) >= SHINGLE:
        shingles = {joined[i:i + SHINGLE] for i in range(len(joined) - SHINGLE + 1)}
        hit = sum(1 for s in shingles if s in page_norm) / len(shingles)
        if hit >= 0.6:
            return "≈", f"{hit:.0%} 片段命中（可能改写或截断）", ""
        if page.lossy:
            return "!", "原文解码有替换字符，未找到不能下结论", ""
        return "✗", (f"{hit:.0%} 片段命中" if hit else "未找到"), ""
    if page.lossy:
        return "!", "原文解码有替换字符，未找到不能下结论", ""
    return "✗", "未找到", ""


def quotes_in(cell):
    """取出引号内的摘录；返回 (摘录列表, 引号外是否还有实质文字)。"""
    found = [next(g for g in m.groups() if g) for m in QUOTE_RE.finditer(cell)]
    if not found:
        return [cell.strip()], False
    rest = QUOTE_RE.sub("", cell)
    rest = re.sub(r"工具转述|[\s，。、；：,.;:（）()\[\]【】—\-]+", "", rest)
    return found, len(rest) >= 6


# ---------- 抓取 ----------

def html_to_text(raw):
    raw = re.sub(r"(?is)<(script|style|noscript|svg|template)\b.*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<br\s*/?>|</(p|div|li|h[1-6]|tr|td|th|pre|blockquote|section|article)>", "\n", raw)
    return html.unescape(re.sub(r"(?s)<[^>]+>", " ", raw))


def _public(ip):
    try:
        a = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return False
    if a.version == 6:
        embedded = a.ipv4_mapped or a.sixtofour or (ipaddress.IPv4Address(int(a) & 0xFFFFFFFF) if a in NAT64 else None)
        if embedded is not None and not _public(str(embedded)):
            return False
    return a.is_global and not a.is_multicast


def _check_host(host, allow_hosts):
    if not host:
        raise FetchError("网址没有主机名")
    if host in allow_hosts:
        return
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        raise FetchError(f"无法解析 {host}")
    for info in infos:
        if not _public(info[4][0]):
            raise FetchError(f"{host} 解析到非公网地址 {info[4][0]}（需要时用 --allow-host 显式放行）")


def _opener(allow_hosts):
    allow = tuple(allow_hosts)

    class Guard:
        def connect(self):
            super().connect()
            peer = self.sock.getpeername()[0]
            if self.host not in allow and peer not in allow and not _public(peer):
                self.sock.close()
                raise FetchError(f"实际连接到非公网地址 {peer}")

    class GuardHTTP(Guard, http.client.HTTPConnection):
        pass

    class GuardHTTPS(Guard, http.client.HTTPSConnection):
        pass

    class H(urllib.request.HTTPHandler):
        def http_open(self, req):
            return self.do_open(GuardHTTP, req)

    class HS(urllib.request.HTTPSHandler):
        def https_open(self, req):
            return self.do_open(GuardHTTPS, req, context=self._context)

    class Redirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            parts = urllib.parse.urlsplit(newurl)
            if parts.scheme not in ("http", "https"):
                raise FetchError(f"跳转到不支持的协议 {parts.scheme}")
            _check_host(parts.hostname, allow)
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    return urllib.request.build_opener(urllib.request.ProxyHandler({}), H(),
                                       HS(context=ssl.create_default_context()), Redirect())


def _read_limited(resp, deadline):
    chunks, total = [], 0
    while True:
        if time.monotonic() > deadline:
            raise FetchError(f"抓取超过 {TOTAL_TIMEOUT} 秒")
        chunk = resp.read(65536)
        if not chunk:
            return b"".join(chunks)
        total += len(chunk)
        if total > MAX_RAW:
            raise FetchError(f"正文超过 {MAX_RAW // 1048576} MB 上限")
        chunks.append(chunk)


def _decompress(body, encoding):
    encoding = (encoding or "").lower().strip()
    if encoding in ("", "identity"):
        return body
    if encoding not in ("gzip", "x-gzip", "deflate"):
        raise FetchError(f"不支持的内容编码 {encoding}")
    for wbits in ((16 + zlib.MAX_WBITS,) if "gzip" in encoding else (zlib.MAX_WBITS, -zlib.MAX_WBITS)):
        d = zlib.decompressobj(wbits)
        try:
            out = d.decompress(body, MAX_TEXT)
        except zlib.error:
            continue
        if d.unconsumed_tail:
            raise FetchError("解压后正文超过上限")
        return out
    raise FetchError(f"{encoding} 解压失败")


def _decode(body, declared):
    """返回 (正文, 是否有替换字符)。先按声明的编码严格解码，失败再退回替换方式。"""
    charset = declared
    if not charset:
        m = re.search(rb"<meta[^>]+charset=[\"']?([A-Za-z0-9_\-]+)", body[:8192], re.I)
        if m:
            charset = m.group(1).decode("ascii", "ignore")
    candidates = [charset] if charset else ["utf-8", "gb18030"]
    for cs in candidates:
        try:
            return body.decode(cs), False
        except (LookupError, UnicodeDecodeError):
            continue
    for cs in candidates + ["utf-8"]:
        try:
            return body.decode(cs, errors="replace"), True
        except LookupError:
            continue
    return body.decode("utf-8", errors="replace"), True


def cache_dir_for(run_id):
    return os.path.join(common.HOST_DIR, "cache", run_id)


def _cache_index(cache_dir):
    entries = {}
    for line in (common.read(os.path.join(cache_dir, "index.jsonl"), "") or "").splitlines():
        try:
            e = json.loads(line)
            entries[e["url"]] = e
        except (ValueError, KeyError, TypeError):
            continue
    return entries


def cache_get(cache_dir, url):
    entry = _cache_index(cache_dir).get(url)
    if not entry:
        return None
    text = common.read(os.path.join(cache_dir, entry.get("file", "")))
    if text is None or common.sha256_bytes(text.encode("utf-8")) != entry.get("text_sha256"):
        return None
    return text, entry


def cache_put(cache_dir, url, final_url, ctype, body, text, lossy):
    os.makedirs(cache_dir, exist_ok=True)
    name = hashlib.sha256(url.encode()).hexdigest()[:40] + ".txt"
    common.write_atomic(os.path.join(cache_dir, name), text)
    entry = {"url": url, "final_url": final_url, "fetched_at": common.now_iso(), "content_type": ctype,
             "body_sha256": common.sha256_bytes(body), "text_sha256": common.sha256_bytes(text.encode("utf-8")),
             "bytes": len(body), "file": name, "lossy": lossy}
    with open(os.path.join(cache_dir, "index.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def fetch_url(url, cache_dir, allow_hosts=()):
    """返回 Page。失败抛 FetchError。缓存在 .host/ 下（不在成员会写的场次目录里）。"""
    hit = cache_get(cache_dir, url)
    if hit:
        text, entry = hit
        lossy = bool(entry.get("lossy"))
        return Page(text, f"缓存（抓取于 {entry.get('fetched_at')}）" + ("；解码有替换字符" if lossy else ""), lossy)
    candidates, note = [url], ""
    m = ARXIV_PDF_RE.match(url)
    if m:  # 本机没有 PDF 提取工具，arXiv 论文改查 HTML 版和摘要页
        candidates = [f"https://arxiv.org/html/{m.group(1)}{m.group(2) or ''}", f"https://arxiv.org/abs/{m.group(1)}"]
        note = "arXiv PDF 改查 HTML/摘要页"
    opener, last = _opener(allow_hosts), "抓取失败"
    for cand in candidates:
        if not cand.isascii():
            cand = urllib.parse.quote(cand, safe=":/?#[]@!$&'()*+,;=%~")
        parts = urllib.parse.urlsplit(cand)
        try:
            if parts.scheme not in ("http", "https"):
                raise FetchError(f"不支持的协议 {parts.scheme}")
            _check_host(parts.hostname, allow_hosts)
            deadline = time.monotonic() + TOTAL_TIMEOUT
            req = urllib.request.Request(cand, headers={"User-Agent": UA, "Accept-Encoding": "gzip, deflate"})
            with opener.open(req, timeout=SOCKET_TIMEOUT) as resp:
                ctype = resp.headers.get("Content-Type", "")
                body = _decompress(_read_limited(resp, deadline), resp.headers.get("Content-Encoding"))
                final = resp.geturl()
                declared = resp.headers.get_content_charset()
            if "pdf" in ctype.lower() or body[:5] == b"%PDF-":
                raise FetchError("PDF 无法在本机提取文字")
            text, lossy = _decode(body, declared)
            if "html" in ctype.lower() or re.search(r"(?i)<html|<body", text[:2000]):
                text = html_to_text(text)
        except FetchError as e:
            last = str(e)
            continue
        except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as e:
            last = f"{type(e).__name__}: {e}"
            continue
        cache_put(cache_dir, url, final, ctype, body, text, lossy)
        notes = [n for n in (note, "解码有替换字符" if lossy else "") if n]
        return Page(text, "；".join(notes), lossy)
    raise FetchError(last)


def default_roots(run_dir=None):
    """授权的本机资料目录：OpenClaw 文档，以及问题包“参考资料”里列出的路径。"""
    roots = []
    for pat in (os.path.expanduser("~/.openclaw/tools/*/lib/node_modules/openclaw/docs"),
                "/usr/lib/node_modules/openclaw/docs", "/usr/local/lib/node_modules/openclaw/docs"):
        roots += [p for p in glob.glob(pat) if os.path.isdir(p)]
    if run_dir:
        run = common.load_run(run_dir, required=False)
        prob = common.read(common.problem_path(run_dir, run), "") or ""
        refs = common.section(prob, "参考资料") or ""
        for p in PATH_RE.findall(refs):
            p = p.rstrip(".,;:")
            if os.path.exists(p):
                roots.append(p)
    return roots


def resolve_local(path, roots, run_dir):
    real = os.path.realpath(path)
    if not os.path.isfile(real):
        return None, "本机路径不存在"
    if os.path.getsize(real) > MAX_LOCAL:
        return None, f"本机文件超过 {MAX_LOCAL // 1048576} MB"
    run_real = os.path.realpath(run_dir)
    inside = real.startswith(run_real + os.sep)
    for root in roots:
        r = os.path.realpath(root)
        if not (real == r or real.startswith(r + os.sep)):
            continue
        if inside:  # 场次目录里只认问题包明确列出、且不是成员产物目录的资料
            if not r.startswith(run_real + os.sep) or MEMBER_DIRS.match(os.path.relpath(r, run_real).split(os.sep)[0]):
                continue
        return real, ""
    if inside:
        return None, ("场次目录里的文件是成员或主持自存的副本，不能作为独立来源；"
                      "用户提供的资料请放在单独目录，并在问题包“参考资料”里列出")
    return None, "本机路径不在授权目录（OpenClaw 文档、问题包参考资料、--allow-root）"


def load_local(real):
    with open(real, encoding="utf-8", errors="replace") as f:
        text = f.read()
    return html_to_text(text) if real.endswith((".html", ".htm")) else text


# ---------- 读取证据行 ----------

def rows_from_jsonl(path):
    rows, errors = [], []
    for ln, line in enumerate((common.read(path, "") or "").splitlines(), 1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except ValueError as e:
            errors.append((ln, "?", f"不是合法 JSON（{e}）"))
            continue
        if not isinstance(obj, dict) or not obj.get("id"):
            errors.append((ln, "?", "缺少 id"))
            continue
        quote = str(obj.get("quote") or "").strip()
        if len(quote) >= 2 and quote[0] in "\"“「" and quote[-1] in "\"”」":
            quote = quote[1:-1]
        rows.append({"id": str(obj["id"]), "type": str(obj.get("type") or ""), "src": str(obj.get("url") or "").strip(),
                     "quotes": [quote] if quote else [], "outside": False,
                     "note": str(obj.get("note") or ""), "line": ln})
    return rows, errors


def _source_from_cells(cells, bases):
    for cell in cells:
        u = URL_RE.search(cell)
        if u:
            return u.group(0).rstrip(".,;:")
        p = PATH_RE.search(cell)
        if p and os.path.exists(p.group(1)):
            return p.group(1)
        for rel in REL_PATH_RE.findall(cell):
            for base in bases:
                cand = os.path.join(base, rel)
                if os.path.isfile(cand):
                    return cand
    return ""


def rows_from_markdown(path, bases=()):
    """旧格式：编号｜标题｜链接｜原始出处｜类型｜"摘录"（一行一条，摘录在最后一栏）。"""
    rows, errors, by_id, prev = [], [], {}, ""
    head = re.compile(rf"^\s*(?:[-*+]\s*|\|\s*)?(?:\*\*)?({common.EID_RE})(?:\*\*)?(?![0-9A-Za-z])")
    for ln, line in enumerate((common.read(path, "") or "").splitlines(), 1):
        m = head.match(line)
        if not m:
            continue
        s = line.strip()
        s = s[1:] if s.startswith("|") else s
        s = s[:-1] if s.endswith("|") and not s.endswith("\\|") else s
        cells = [c.strip() for c in re.split(r"(?<!\\)[｜|]", s, maxsplit=5)]
        if len(cells) < 6:
            errors.append((ln, m.group(1), f"只有 {len(cells)} 栏，应为 6 栏（编号｜标题｜链接｜原始出处｜类型｜摘录）"))
            continue
        _, title, link, origin, typ, quote_cell = cells
        eid = m.group(1)
        if LEGACY_EXEMPT_RE.match(typ) or typ in EXEMPT_TYPES:
            src = "-"
        else:
            src = _source_from_cells([link, origin, title], bases)
            if not src:
                ref = REF_RE.search(title + " " + link)
                if ref:
                    src = by_id.get(ref.group(1), "")
                elif "同上" in link:
                    src = prev
        by_id[eid] = src
        prev = src
        quotes, outside = quotes_in(quote_cell.replace("\\|", "|"))
        rows.append({"id": eid, "type": typ, "src": src, "quotes": [q for q in quotes if q], "outside": outside,
                     "note": "工具转述" if "工具转述" in quote_cell else "", "line": ln})
    return rows, errors


# ---------- 主流程 ----------

def load_source(src, run_dir, roots, allow_hosts, cache_dir):
    """返回 (Page 或 None, 说明)。"""
    try:
        if src.startswith("/"):
            real, why = resolve_local(src, roots, run_dir)
            return (Page(load_local(real), "本机文件"), "") if real else (None, why)
        if src.startswith(("http://", "https://")):
            page = fetch_url(src, cache_dir, allow_hosts)
            return page, ""
        return None, "来源既不是网址也不是本机绝对路径"
    except (FetchError, OSError) as e:
        return None, str(e)


def check_rows(rows, run_dir, roots, allow_hosts, cache_dir):
    pages, results = {}, []
    for r in rows:
        typ, src = r["type"], r["src"]
        if src == "-" or typ in EXEMPT_TYPES:
            results.append((r, "—", "计算、实测、假设或无来源推理：主持复现或直接判级", ""))
            continue
        if not src:
            results.append((r, "!", "没有来源链接或路径", ""))
            continue
        if not r["quotes"]:
            results.append((r, "!", "缺少摘录", ""))
            continue
        if src not in pages:
            pages[src] = load_source(src, run_dir, roots, allow_hosts, cache_dir)
        page, why = pages[src]
        if page is None:
            results.append((r, "!", why, ""))
            continue
        outcomes = [match_quote(q, page) for q in r["quotes"]]
        mark = min((o[0] for o in outcomes), key="!✗≈✓".index)
        notes = [o[1] for o in outcomes if o[1]]
        if page.note and page.note != "本机文件":
            notes.insert(0, page.note)
        if r["note"]:
            notes.insert(0, f"稿件自标{r['note']}")
        if r["outside"]:
            notes.append("引号外另有文字（未核对）")
        context = next((o[2] for o in outcomes if o[2]), "")
        results.append((r, mark, "；".join(notes), context))
    return results


def accepted_evidence_files(run, round_n):
    files = []
    for tid, t in run.get("tasks", {}).items():
        if not re.fullmatch(rf"R{round_n}-[A-Z]", tid):
            continue
        acc = [a for a in t["attempts"] if a["status"] == "accepted"]
        if acc:
            files += [o["rel"] for o in acc[-1]["outputs"] if o.get("evidence_prefix")]
    return sorted(files)


def _resolve_file(run_dir, f):
    for cand in ([f] if os.path.isabs(f) else [os.path.join(run_dir, f), os.path.abspath(f)]):
        if os.path.isfile(cand):
            return os.path.abspath(cand)
    raise UsageError(f"证据文件不存在：{f}（相对路径按场次目录解析）")


def run(run_dir, files=(), out=None, allow_hosts=(), allow_roots=(), bases=(), round_n=None):
    run_dir, run_id = common.run_paths(run_dir)
    run_rec = common.load_run(run_dir, required=False)
    common.require_active(run_rec)
    rels = []
    if round_n is not None:
        if not run_rec:
            raise UsageError("--round 只用于 v10 场次（有 run.json）")
        rels = accepted_evidence_files(run_rec, round_n)
        if not rels:
            raise UsageError(f"第 {round_n} 轮还没有通过验收的证据文件")
    paths = [_resolve_file(run_dir, f) for f in list(rels) + list(files or [])]
    if not paths:
        raise UsageError("要给出证据文件，或用 --round N 核对该轮全部已验收的证据文件")
    if out is None:
        stem = f"r{round_n}" if round_n is not None else "quotes-" + os.path.splitext(os.path.basename(paths[0]))[0]
        out = os.path.join(run_dir, "verify", f"{stem}.md")
    elif not os.path.isabs(out):  # 相对路径：从工作区根写的（已落在场次目录里）照用，否则按场次目录解析
        cand = os.path.abspath(out)
        out = cand if cand.startswith(run_dir + os.sep) else os.path.join(run_dir, out)
    roots = default_roots(run_dir) + list(allow_roots) + list(bases)
    all_rows, errors, shown, per_file = [], [], {}, {}
    for p in paths:
        label = os.path.relpath(p, run_dir) if p.startswith(run_dir + os.sep) else os.path.basename(p)
        rows, errs = rows_from_jsonl(p) if p.endswith(".jsonl") else rows_from_markdown(p, bases)
        for r in rows:
            shown[id(r)] = label
        all_rows += rows
        errors += [(label,) + e for e in errs]
        per_file[label] = {"sha256": common.sha256_file(p), "rows": len(rows), "errors": len(errs)}
    results = check_rows(all_rows, run_dir, roots, allow_hosts, cache_dir_for(run_id))
    counts = {k: 0 for k in "✓≈✗!—"}
    lines = ["| 编号 | 来源稿 | 结果 | 说明 | 命中处上下文 | 来源 |", "|---|---|---|---|---|---|"]
    for r, mark, note, ctx in results:
        counts[mark] += 1
        lines.append(f"| {r['id']} | {shown[id(r)]} | {mark} | {note.replace('|', '／')} | {ctx} | "
                     f"{r['src'] if r['src'] != '-' else ''} |")
    total = len(all_rows) + len(errors)
    summary = (f"共 {total} 条候选证据：解析 {len(all_rows)}，格式错误 {len(errors)}；"
               f"✓ {counts['✓']}  ≈ {counts['≈']}  ✗ {counts['✗']}  ! {counts['!']}  — {counts['—']}")
    legend = ("说明：✓ 文字在来源中按顺序、近距离、在词边界上匹配（只是机械匹配，不代表支持主张）；≈ 需人工复核"
              "（大小写、格式、省略过短或跨度大、部分命中）；✗ 未找到；! 无法核对（来源缺失、抓取失败、不在授权目录、解码有损）；"
              "— 计算、实测或无来源推理，主持另行处理。")
    report = [summary, "", legend, ""] + lines
    if errors:
        report += ["", "## 格式错误（未核对，需席位改正或主持人工处理）", ""]
        report += [f"- {label} 第 {ln} 行 {eid}：{msg}" for label, ln, eid, msg in errors]
    text = "\n".join(report) + "\n"
    common.write_atomic(out, text)
    if run_rec is not None and out.startswith(run_dir + os.sep):
        run_rec = common.load_run(run_dir)
        run_rec.setdefault("quotes", {})[os.path.relpath(out, run_dir)] = {
            "at": common.now_iso(), "files": per_file, "counts": counts, "errors": len(errors)}
        common.save_run(run_dir, run_rec)
    return text, counts, len(errors)
