#!/usr/bin/env python3
"""
慧博研报客户端 · 双后端（终端 sys.hibor.com.cn / 官网 www.hibor.com.cn）

纯标准库实现（urllib / html.parser 思路用正则替代，保持与参考方案一致的锚点解析）。
统一行模型（normalize 后）：title/broker/authors/date/rating/pages/size_kb/category/
industry/stock_name/stock_code/sharer/source/web_url/did/abstract

安全红线：所有对外输出必须经 mask()；不得打印 resp.geturl() 原文。
"""

import html as H
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

# ───────────────────────── 常量 ─────────────────────────

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
     "(KHTML, like Gecko) Version/17.4 Safari/605.1.15")

TERMINAL_BASE = "http://sys.hibor.com.cn"
WEB_BASE = "https://www.hibor.com.cn"

REQUEST_GAP = 0.5          # 相邻请求间隔（秒）
TIMEOUT = 25

# --months → 终端 time 参数（就近取）
TERM_TIME_LADDER = [(1, "1"), (3, "3"), (6, "6"), (12, "12"), (24, "24"), (999, "25")]
# --months → 官网 sjfw 参数
WEB_TIME_LADDER = [(1, "1"), (3, "3"), (6, "6"), (12, "12"), (24, "24")]

AREA_MAP = {               # --area → 终端 area / 官网 cxzd
    "title":   ("DocTitle", "bt"),
    "company": ("Company", "bt"),
    "code":    ("Company_code", "bt"),
    "broker":  ("DocPublish", "jg"),
    "author":  ("DocAuthor", "zz"),
    "rating":  ("Comment", "pj"),
    "all":     ("all", "qb(zy)"),
}

DOC_TYPE_MAP = {           # --doc-type 中文名或数字 → 终端 docType
    "全部": "0", "宏观经济": "13", "投资策略": "4", "行业分析": "2", "公司调研": "1",
    "债券": "16", "债券研究": "16", "晨会早刊": "14", "机构资讯": "5", "期货": "8",
    "期货研究": "8", "股指期货": "15", "期权": "23", "期权研究": "23", "基金": "6",
    "基金频道": "6", "外汇": "17", "外汇研究": "17", "港美": "9", "港美研究": "9",
    "金融工程": "18", "投资组合": "19", "融资融券": "20", "新股研究": "21",
    "并购重组": "22",
}

rWS = r"[\s　\xa0]+"    # 空白类：普通空白 + 全角空格 + nbsp


# ───────────────────────── 异常 ─────────────────────────

class HiborError(Exception):
    """基类；str(e) 已脱敏，可直出用户。"""

class TokenExpired(HiborError):        # 终端令牌过期（302 → /mb404.htm）
    pass

class TerminalRejected(HiborError):    # → /mbbusy.html
    pass

class WebSessionExpired(HiborError):   # 官网会话失效（msg3 / 展开全文）
    pass

class WebContentMissing(HiborError):   # 官网库无此内容（终端独有报告）
    pass

class AuthNeeded(HiborError):          # 需要用户配置凭据
    pass

class NetworkError(HiborError):
    pass

class ParseError(HiborError):
    pass


# ───────────────────────── 脱敏 ─────────────────────────

def mask(text):
    """令牌/账号/密码脱敏：任何上下文对外输出前过一遍。"""
    if not text:
        return text
    s = str(text)
    s = re.sub(r"(?i)(abc|def|xyz|keyy|pwd|uPwd|id|did|ncid)=[^&\s'\"<>]+", r"\1=<x>", s)
    s = re.sub(r"fromname=[^&\s'\"<>]+", "fromname=<user>", s)
    s = re.sub(r"uName=[^&\s'\"<>]+", "uName=<user>", s)
    return s


def _nearest(months, ladder):
    for limit, code in ladder:
        if months <= limit:
            return code
    return ladder[-1][1]


# ───────────────────────── HTTP 底座 ─────────────────────────

import http.cookiejar

class Http:
    """单并发、限速、自动 cookie、终态 URL 检查。"""

    def __init__(self):
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar))
        self.opener.addheaders = [("User-Agent", UA)]
        self._last = 0.0

    def _throttle(self):
        dt = time.time() - self._last
        if dt < REQUEST_GAP:
            time.sleep(REQUEST_GAP - dt)
        self._last = time.time()

    def get(self, url, referer=None, headers=None, decode=None):
        return self._req("GET", url, None, referer, headers, decode)

    def post(self, url, form, referer=None, headers=None, decode=None):
        data = urllib.parse.urlencode(form).encode("utf-8")
        return self._req("POST", url, data, referer, headers, decode)

    def _req(self, method, url, data, referer, headers, decode):
        self._throttle()
        hdrs = dict(headers or {})
        if referer:
            hdrs["Referer"] = referer
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        last_err = None
        for attempt in range(3):                      # 网络/5xx 退避重试 ≤2 次
            try:
                resp = self.opener.open(req, timeout=TIMEOUT)
                raw = resp.read()
                final = resp.geturl()
                status = getattr(resp, "status", 200) or 200
                if "mb404.htm" in final:
                    raise TokenExpired("终端令牌过期或缺失（跳到 mb404）")
                if "mbbusy.html" in final:
                    raise TerminalRejected("终端拒绝访问（令牌缺失或限流）")
                if status == 404:
                    raise NetworkError("WAF/404（退避重试中）")
                charset = decode
                if not charset:
                    m = re.search(rb"charset=([\w-]+)", raw[:800])
                    charset = m.group(1).decode("ascii", "ignore") if m else "utf-8"
                try:
                    text = raw.decode(charset, "ignore")
                except LookupError:
                    text = raw.decode("utf-8", "ignore")
                return text, final
            except urllib.error.HTTPError as e:
                if e.code in (500, 502, 503, 504) and attempt < 2:
                    time.sleep(2 * (attempt + 1)); continue
                last_err = f"HTTP {e.code}"
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                last_err = type(e).__name__
                if attempt < 2:
                    time.sleep(2 * (attempt + 1)); continue
        raise NetworkError(f"请求失败：{mask(last_err)}")


# ───────────────────────── 终端解析 ─────────────────────────

def _txt(fragment):
    """去标签 → unescape → 压空白。"""
    s = re.sub(r"<[^>]+>", "", fragment)
    s = H.unescape(s)
    return re.sub(rWS, " ", s).strip()


def parse_terminal_list(html_text):
    """终端列表页 → 行列表（未含摘要）。页面无『无结果』文案，0 行即无结果。"""
    rows = []
    for tr in re.findall(r"<tr[^>]*onmouseover[^>]*>(.*?)</tr>", html_text, re.S):
        tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
        if len(tds) < 8:
            continue
        # 标题列：<a title="完整标题" href="/center/maibo/doc_detail.asp?id=<enc>"
        a = re.search(r'<a[^>]*title="([^"]+)"[^>]*href="([^"]+)"', tds[0]) or \
            re.search(r'<a[^>]*href="([^"]+)"[^>]*title="([^"]+)"', tds[0])
        if not a:
            continue
        title = H.unescape(a.group(1))
        href = a.group(2)
        mid = re.search(r"doc_detail\.asp\?id=([^&\"']+)", href)
        did = re.search(r"Yiyuedu\('(\d+)'", tr)
        category = _txt(tds[2]) if len(tds) > 2 else ""
        industry = ""
        if len(tds) > 3:
            m = re.search(r'<span[^>]*title="([^"]*)"', tds[3])
            industry = H.unescape(m.group(1)) if m else _txt(tds[3])
        sub = _txt(tds[4]) if len(tds) > 4 else ""
        authors = ""
        for td in tds:
            if "gaojisousuo" in td:
                authors = "，".join(_txt(x) for x in re.findall(r"<a[^>]*>(.*?)</a>", td, re.S) if _txt(x))
                break
        share_time, pages, size_kb = "", "", ""
        for td in tds:
            t = _txt(td)
            m = re.match(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$", t)
            if m and not share_time:
                share_time = t
            m = re.match(r"(\d+)页$", t)
            if m and not pages:
                pages = m.group(1)
            # %26keyy 会读成 26K —— 负向断言排除
            m = re.match(r"(\d[\d,]*)\s*K$", t)
            if m and not size_kb:
                size_kb = m.group(1)
        if not (title and mid):
            continue
        rows.append({
            "title": title,
            "enc_id": mid.group(1),
            "did": did.group(1) if did else "",
            "category": category, "industry": industry, "sub": sub,
            "authors": authors, "share_time": share_time,
            "pages": pages, "size_kb": size_kb.replace(",", "") if size_kb else "",
        })
    return rows


def _field(html_text, label):
    """详情页 info 表字段：`label：</xxx><span>…[<a title="全名">截断文字</a>…]</span>`。
    链接文字可能截断，优先取 <a title> 属性；多个 <a> 用『，』连接。"""
    m = re.search(label + r"：?\s*(?:</[a-z]+>)?\s*<span[^>]*>(.*?)</span>", html_text, re.S)
    if not m:
        return ""
    seg = m.group(1)
    titles = re.findall(r'<a[^>]*title="([^"]+)"', seg)
    if titles:
        return H.unescape("，".join(titles))
    links = [_txt(x) for x in re.findall(r"<a[^>]*>(.*?)</a>", seg, re.S)]
    links = [x for x in links if x]
    if links:
        return "，".join(links)
    return _txt(seg)


def parse_terminal_detail(html_text):
    """终端详情页 → 全字段 + 摘要。"""
    out = {
        "stock_name": _field(html_text, "股票名称"),
        "stock_code": _field(html_text, "股票代码"),
        "broker":     _field(html_text, "研报出处"),
        "authors":    _field(html_text, "研报作者"),
        "category":   _field(html_text, "研报栏目"),
        "sharer":     _field(html_text, "分享者"),
        "rating":     _field(html_text, "推荐评级"),
    }
    m = re.search(r"研报大小：?\s*(?:</[a-z]+>)?\s*<span[^>]*>([^<]+)</span>", html_text)
    out["size_kb"] = m.group(1).strip().replace(",", "").rstrip("Kk ") if m else ""
    m = re.search(r"分享时间：?\s*(?:</[a-z]+>)?\s*<span[^>]*>([^<]+)</span>", html_text)
    out["share_time"] = m.group(1).strip() if m else ""
    m = re.search(r"研报页数：?\s*(?:</[a-z]+>)?\s*<span[^>]*>([^<]+)</span>", html_text)
    out["pages"] = re.search(r"(\d+)", m.group(1)).group(1) if m and re.search(r"(\d+)", m.group(1)) else ""
    m = re.search(r"collect\('(\d+)'", html_text)
    out["did"] = m.group(1) if m else ""
    m = re.search(r"<h1[^>]*class=\"title\"[^>]*>\s*<span>([^<]+)</span>", html_text) or \
        re.search(r"<title>([^<]+)</title>", html_text)
    out["title"] = H.unescape(m.group(1).strip()) if m else ""

    # 官网桥接 id（分享按钮/二维码参数里）
    hexes = re.findall(r"(?:data%2f|wap_detail\.aspx%3f?%3f?id%3d)([0-9a-f]{32})", html_text, re.I)
    out["web_hex"] = hexes[0] if hexes else ""

    # 摘要：zhaiyao-content 到 <div class="open" 之间每个 <p>
    m = re.search(r'<div class="zhaiyao-content">(.*?)<div class="open"', html_text, re.S)
    paras = []
    if m:
        for p in re.findall(r"<p>(.*?)</p>", m.group(1), re.S):
            p = re.sub(r'<font style="display:none;">.*?</font>', "", p, flags=re.S)
            t = re.sub(rWS, " ", H.unescape(re.sub(r"<[^>]+>", "", p))).strip()
            if t:
                paras.append(t)
    out["abstract"] = "\n".join(paras)
    return out


# ───────────────────────── 官网解析 ─────────────────────────

def parse_web_search(fragment):
    """官网搜索片段 → (rows, total)。未登录返回 (None, 0) 由调用方判 WebSessionExpired。"""
    if 'Box_detail("msg3"' in fragment or "/login.html" in fragment and "result-dataitem" not in fragment:
        return None, 0
    if "没有找到相关记录" in fragment:
        return [], 0
    total = 0
    m = re.search(r'id="hidTotal"\s+value="(\d+)"', fragment)
    if m:
        total = int(m.group(1))
    rows = []
    for item in re.findall(r'<div class="result-dataitem">(.*?)(?=<div class="result-dataitem">|$)', fragment, re.S):
        a = re.search(r'<a href="(/data/[0-9a-f]{32}\.html)"[^>]*>(.*?)</a>', item, re.S)
        if not a:
            continue
        title = H.unescape(re.sub(r"<[^>]+>", "", a.group(2))).strip()
        spans_per_group = re.findall(r'<div class="result-data1">(.*?)</div>', item, re.S)
        g1 = re.findall(r"<span[^>]*>(.*?)</span>", spans_per_group[0], re.S) if len(spans_per_group) > 0 else []
        g2 = re.findall(r"<span[^>]*>(.*?)</span>", spans_per_group[1], re.S) if len(spans_per_group) > 1 else []
        stock = _txt(g1[1]) if len(g1) > 1 else ""
        sn = sc = ""
        m2 = re.match(r"(\d{6})\(([^)]+)\)", stock)
        if m2:
            sc, sn = m2.group(1), m2.group(2)
        rows.append({
            "title": title,
            "web_hex": a.group(1).split("/data/")[1].split(".")[0],
            "category": _txt(g1[0]) if g1 else "",
            "stock_name": sn or stock, "stock_code": sc,
            "broker": _txt(g1[2]) if len(g1) > 2 else "",
            "authors": _txt(g1[3]) if len(g1) > 3 else "",
            "date": (_txt(g2[0]) if g2 else "")[:10],
            "rating": _txt(g2[1]) if len(g2) > 1 else "",
            "size_kb": re.sub(r"\D", "", _txt(g2[2]) if len(g2) > 2 else ""),
            "pages": re.sub(r"\D", "", _txt(g2[3]) if len(g2) > 3 else ""),
            "sharer": _txt(g2[4]).replace("分享者：", "") if len(g2) > 4 else "",
        })
    return rows, total


def parse_web_shell(html_text):
    """官网详情壳页 → ncid（无 → None 表示文档不存在）。"""
    m = re.search(r"var\s+ncid\s*=\s*'([^']+)'", html_text)
    return m.group(1) if m else None


def parse_web_content(fragment):
    """官网 NewContent 片段 → 字段+摘要。返回 (fields, truncated)。
    注：片段内 .title-info 是栏目头「研究报告内容」，真实标题取分享链接的
    title= 参数（urlencoded），失败则留空由调用方用列表行标题补。"""
    truncated = "展开全文" in fragment
    out = {}
    for label, key in (("日期", "share_time"), ("研报出处", "broker"),
                       ("股票名称", "stock_name"), ("股票代码", "stock_code"),
                       ("研报栏目", "category")):
        m = re.search(label + r"：?\s*(?:</[a-z]+>)?\s*(?:<i[^>]*>|<span[^>]*>|)([^<]*)", fragment)
        out[key] = _txt(m.group(1)) if m else ""
    m = re.search(r"分享者：?\s*<i[^>]*>([^<]*)", fragment)
    out["sharer"] = _txt(m.group(1)) if m else ""
    m = re.search(r"推荐评级：.*?<a[^>]*>([^<]*)</a>", fragment, re.S)
    out["rating"] = _txt(m.group(1)) if m else ""
    authors = [_txt(a) for a in re.findall(r'class="author".*?<a[^>]*>(.*?)</a>', fragment, re.S)]
    out["authors"] = "，".join(a for a in authors if a)
    m = re.search(r"<i>(\d+)\s*页</i>", fragment)
    out["pages"] = m.group(1) if m else ""
    m = re.search(r"<i>([\d,]+)\s*KB</i>", fragment)
    out["size_kb"] = m.group(1).replace(",", "") if m else ""
    m = re.search(r"share\.php\?title=([^&\"']+)", fragment)
    out["title"] = urllib.parse.unquote(m.group(1)) if m else ""
    paras = []
    m = re.search(r'class="doc-abstruct">(.*?)(?:<div class="error-wrap"|$)', fragment, re.S)
    if m:
        for p in re.findall(r"<p>(.*?)</p>", m.group(1), re.S):
            p = re.sub(r'<font style="display:none;">.*?</font>', "", p, flags=re.S)
            t = re.sub(rWS, " ", H.unescape(re.sub(r"<[^>]+>", "", p))).strip()
            if t:
                paras.append(t)
    out["abstract"] = "\n".join(paras)
    return out, truncated


# ───────────────────────── 后端 A：终端 ─────────────────────────

class TerminalBackend:
    source = "terminal"
    # 令牌参数必须按真实 URL 顺序拼接：abc,def,vidd,keyy,xyz,op
    # （实测顺序错会被服务端 mbbusy 拒绝）
    CANON_ORDER = ("abc", "def", "vidd", "keyy", "xyz", "op")

    def __init__(self, tokens, http=None):
        self.t = dict(tokens)
        self.http = http or Http()

    def _qs(self, extra):
        parts = [f"{k}={self.t[k]}" for k in self.CANON_ORDER if self.t.get(k)]
        parts += [f"{urllib.parse.quote(str(k))}={urllib.parse.quote(str(v), safe='')}"
                  for k, v in (extra or {}).items() if v is not None]
        return "&".join(parts)

    def validate(self):
        """一次列表请求当校验。"""
        self.search("测试", max_pages=1, area="title")
        return True

    def search(self, keyword, area="title", months=6, doc_type="0", max_pages=3):
        t_area, _ = AREA_MAP.get(area, AREA_MAP["title"])
        t_time = _nearest(months, TERM_TIME_LADDER)
        rows, truncated = [], False
        for page in range(1, max_pages + 1):
            url = (f"{TERMINAL_BASE}/baogao/Docinfo/ListIndexSearchPage?{self._qs({})}"
                   f"&docType={doc_type}&page={page}&area={t_area}"
                   f"&key={urllib.parse.quote(keyword)}&time={t_time}&thes2=0&thes3=0")
            html_text, _ = self.http.get(url, referer=f"{TERMINAL_BASE}/macsystem")
            got = parse_terminal_list(html_text)
            rows.extend(got)
            if len(got) < 50:
                return rows, False
        return rows, True

    def detail(self, enc_id):
        url = (f"{TERMINAL_BASE}/hiborClientDownload/DocDetail/Index?"
               f"id={urllib.parse.quote(enc_id)}&{self._qs({})}")
        html_text, _ = self.http.get(
            url, referer=f"{TERMINAL_BASE}/baogao/Docinfo/ListIndexSearchPage")
        return parse_terminal_detail(html_text)

    def watchlist(self):
        """自选股（默认组）：zixuangugroup.aspx，gb18030，labcodes 竖线分隔。
        必须带 ugroup=默认组（GBK 百分号编码），否则返回空列表。"""
        ugroup = urllib.parse.quote("默认组".encode("gbk"))
        url = (f"{TERMINAL_BASE}/center/customershares/zixuangugroup.aspx"
               f"?ugroup={ugroup}&gid=0&{self._qs({})}")
        html_text, _ = self.http.get(url, referer=f"{TERMINAL_BASE}/macsystem", decode="gb18030")
        m = re.search(r'id="labcodes"[^>]*>([^<]*)<', html_text)
        if not m:
            raise ParseError("自选股页解析失败（无 labcodes）")
        return [c for c in m.group(1).strip().strip("|").split("|") if c]


# ───────────────────────── 后端 B：官网 ─────────────────────────

class WebBackend:
    source = "web"

    def __init__(self, account, password, http=None):
        self.account, self.password = account, password
        self.http = http or Http()

    def login(self):
        self.http.get(f"{WEB_BASE}/")            # 预热拿 safedog-flow-item
        text, _ = self.http.post(
            f"{WEB_BASE}/hiborweb/Login/Enter",
            {"uName": self.account, "pwd": self.password, "chkLogin": "on"},
            referer=f"{WEB_BASE}/login.html",
            headers={"X-Requested-With": "XMLHttpRequest", "Origin": WEB_BASE})
        try:
            status = json.loads(text).get("Status")
        except Exception:
            status = None
        if status != "login":
            # 不重试（防锁定）
            raise AuthNeeded("官网登录失败（凭据或验证码问题），请重新 auth setup")

    def search(self, keyword, area="title", months=6, doc_type="0", max_pages=3):
        # doc_type 仅终端支持；官网分类树(bgfl)结构不同，v1 忽略
        _, w_area = AREA_MAP.get(area, AREA_MAP["title"])
        sjfw = _nearest(months, WEB_TIME_LADDER)
        rows, truncated = [], False
        for page in range(1, max_pages + 1):
            text, _ = self.http.post(
                f"{WEB_BASE}/newweb/HuiSou/sa",
                {"gjc": keyword, "sslb": "1", "sjfw": sjfw, "ys": str(page),
                 "cxzd": w_area, "px": "sj"},
                referer=f"{WEB_BASE}/newweb/HuiSou/s",
                headers={"X-Requested-With": "XMLHttpRequest", "Origin": WEB_BASE})
            got, _total = parse_web_search(text)
            if got is None:
                raise WebSessionExpired("官网会话失效（搜索要求登录）")
            rows.extend(got)
            if len(got) < 10:
                return rows, False
        return rows, True

    def detail(self, web_hex):
        """壳页取 ncid（一次性）→ NewContent。三头缺一不可。"""
        for _ in range(3):
            shell_url = f"{WEB_BASE}/data/{web_hex}.html"
            shell, _ = self.http.get(shell_url)
            ncid = parse_web_shell(shell)
            if not ncid:
                raise WebContentMissing("官网无此文档（终端独有报告）")
            frag, _ = self.http.post(
                f"{WEB_BASE}/hiborweb/DocDetail/NewContent",
                {"ncid": ncid},
                referer=shell_url,
                headers={"X-Requested-With": "XMLHttpRequest", "Origin": WEB_BASE})
            if frag.strip():
                fields, truncated = parse_web_content(frag)
                if truncated:
                    raise WebSessionExpired("官网会话失效（摘要被截断）")
                fields["web_hex"] = web_hex
                return fields
        raise WebContentMissing("NewContent 恒为空体（官网库无此内容）")


# ───────────────────────── 归一化 ─────────────────────────

def normalize(row, detail, source):
    """搜索行 × 详情 → 统一模型（详情优先，列表补缺）。"""
    out = {
        "title":  detail.get("title") or row.get("title", ""),
        "broker": detail.get("broker") or row.get("broker", ""),
        "authors": detail.get("authors") or row.get("authors", ""),
        "date":   (detail.get("share_time") or row.get("share_time") or row.get("date") or "")[:10],
        "rating": detail.get("rating") or row.get("rating", ""),
        "pages":  detail.get("pages") or row.get("pages", ""),
        "size_kb": detail.get("size_kb") or row.get("size_kb", ""),
        "category": detail.get("category") or row.get("category", ""),
        "industry": detail.get("industry") or row.get("industry", ""),
        "stock_name": detail.get("stock_name") or row.get("stock_name", ""),
        "stock_code": detail.get("stock_code") or row.get("stock_code", ""),
        "sharer": detail.get("sharer") or row.get("sharer", ""),
        "source": source,
        "web_url": f"{WEB_BASE}/data/{detail.get('web_hex') or row.get('web_hex', '')}.html"
                   if (detail.get("web_hex") or row.get("web_hex")) else "",
        "did":    detail.get("did") or row.get("did", ""),
        "abstract": detail.get("abstract", ""),
    }
    return out
