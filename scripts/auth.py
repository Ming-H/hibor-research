#!/usr/bin/env python3
"""
凭据与会话管理：macOS Keychain（官网账号）+ 终端令牌 harvesting（WebKit 缓存）。

安全：令牌/密码不落明文日志；缓存文件 0600；全部输出经 mask()。
"""

import glob
import html
import json
import os
import re
import subprocess
import sys
import time

APP_NAME = "慧博智能策略终端"
BUNDLE_ID = "com.shhy.macHB"
SERVICE = "hibor-research"

STATE_DIR = os.path.expanduser(f"~/Library/Application Support/{SERVICE}")
TOKEN_FILE = os.path.join(STATE_DIR, "terminal_tokens.json")
WEB_SESSION_FILE = os.path.join(STATE_DIR, "web_session.json")   # 仅记录账号名与会话状态
CONFIG_FILE = os.path.join(STATE_DIR, "config.json")

CACHE_GLOB = os.path.expanduser(
    f"~/Library/Caches/{BUNDLE_ID}/WebKit/NetworkCache/Version */Records/*/*/*")

TOKEN_KEYS = ("abc", "def", "xyz", "keyy", "vidd", "op")


def _ensure_dirs():
    os.makedirs(STATE_DIR, exist_ok=True)
    for f in (TOKEN_FILE, CONFIG_FILE):
        if os.path.exists(f):
            os.chmod(f, 0o600)


# ───────────────────────── Keychain（官网账号） ─────────────────────────

def keychain_set(account, password):
    subprocess.run(
        ["security", "add-generic-password", "-U", "-s", SERVICE,
         "-a", account, "-w", password],
        check=True, capture_output=True)


def keychain_get(account):
    r = subprocess.run(
        ["security", "find-generic-password", "-s", SERVICE, "-a", account, "-w"],
        capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def keychain_account():
    """config.json 记账号名（0600）；密码只在 Keychain。"""
    try:
        with open(CONFIG_FILE) as f:
            return json.load(f).get("account", "")
    except Exception:
        return ""


def save_account_name(account):
    _ensure_dirs()
    with open(CONFIG_FILE, "w") as f:
        json.dump({"account": account}, f, ensure_ascii=False)
    os.chmod(CONFIG_FILE, 0o600)


def keychain_has():
    acct = keychain_account()
    return bool(acct) and keychain_get(acct) is not None


def keychain_delete():
    acct = keychain_account()
    if acct:
        subprocess.run(["security", "delete-generic-password", "-s", SERVICE, "-a", acct],
                       capture_output=True)


# ───────────────────────── 从 App 导入官网凭据（可选迁移） ─────────────────────────

COOKIES_FILE = os.path.expanduser(
    "~/Library/HTTPStorages/com.shhy.macHB.binarycookies")


def _read_mbuser():
    """binarycookies 里 MBUSER 的值：JSON{username(混淆), pwd(base64)}。"""
    try:
        raw = open(COOKIES_FILE, "rb").read()
    except OSError:
        return None
    import base64 as _b64
    import json as _json
    i = raw.find(b"MBUSER")
    if i < 0:
        return None
    m = re.search(rb"\{\"username\"[^}]*\}", raw[i:i + 400])
    if not m:
        return None
    try:
        d = _json.loads(m.group(0).decode("utf-8", "ignore"))
        d["pwd"] = _b64.b64decode(d.get("pwd", "")).decode("utf-8", "ignore")
        return d
    except Exception:
        return None


def _resolve_account_name():
    """真实账号名：① 缓存重定向里的 fromname=（实测最可靠）② 登录页预填兜底。"""
    for f in glob.glob(CACHE_GLOB):
        try:
            raw = open(f, "rb").read(4000)
        except OSError:
            continue
        for m in re.finditer(rb"fromname=([%A-Za-z0-9_@\.\-]{3,40})", raw):
            v = m.group(1).decode("ascii", "ignore")
            if v.lower() not in ("token", "user"):
                return v
    try:
        import urllib.request
        url = "http://sys.hibor.com.cn/macsystem?at=ld&hardwareInfo=x"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        text = urllib.request.urlopen(req, timeout=15).read().decode("utf-8", "ignore")
        m = re.search(r'id="name_lg"[^>]*value="([^"]+)"', text)
        return m.group(1) if m else ""
    except Exception:
        return ""


def import_from_app():
    """从 App 的 HTTPStorages 读账号密码 → Keychain。密码不回显、不落盘。"""
    d = _read_mbuser()
    if not d or not d.get("pwd"):
        raise RuntimeError("未能在 App 存储中读取凭据（App 未登录过？）")
    account = _resolve_account_name() or d.get("username", "")
    if not account:
        raise RuntimeError("无法解析真实账号名")
    keychain_set(account, d["pwd"])
    save_account_name(account)
    return account


# ───────────────────────── 终端令牌 harvesting ─────────────────────────

def _valid_tokens(cand):
    if not cand.get("abc") or not cand.get("def") or not cand.get("xyz"):
        return False
    for k in ("abc", "def", "xyz", "keyy"):
        v = cand.get(k, "")
        if v and not re.fullmatch(r"[A-Za-z0-9]{6,64}", v):
            return False
    if cand.get("vidd") and not cand.get("vidd", "").isdigit():
        return False
    if cand.get("op") and cand.get("op") not in ("0", "1"):
        return False
    return True


def harvest_tokens(fresh_days=3):
    """扫 WebKit NetworkCache：先近 3 天 mtime（<1s），找不到再全量（~10s）。
    返回按新鲜度降序的候选列表 [{token组, mtime}]。

    分组铁律：**同一 abc 组的参数必须来自同一条 URL**（abc/def/xyz 每次登录
    成套轮换，跨 URL 合并会混批次 → 服务端 mbbusy 拒绝）。隐藏表单/JS 变量
    单独成组，不与 URL 组合并。"""
    files = [f for f in glob.glob(CACHE_GLOB) if not f.endswith("-blob")]
    now = time.time()
    recent = [f for f in files if now - os.path.getmtime(f) < fresh_days * 86400]

    def _merge(groups, key, fields, mtime):
        g = groups.setdefault(key, {"tokens": {}, "mtime": 0})
        g["tokens"].update({k: v for k, v in fields.items() if v})
        g["mtime"] = max(g["mtime"], mtime)

    def scan(paths):
        groups = {}
        for f in paths:
            try:
                head = open(f, "rb").read(2200).decode("utf-8", "ignore")
                blob = f + "-blob"
                body = open(blob, "rb").read(400_000).decode("utf-8", "ignore") \
                    if os.path.exists(blob) else ""
            except OSError:
                continue
            text = html.unescape(head + body)
            if "abc=" not in text and 'name="abc"' not in text:
                continue
            mt = int(os.path.getmtime(f))
            # ① 每条 URL 独立解析、独立成组
            for m in re.finditer(
                    r"(?:https?://sys\.hibor\.com\.cn)?(/[A-Za-z][\x21-\x7e]+)", text):
                url = m.group(1)
                if "abc=" not in url:
                    continue
                q = {}
                for kv in url.split("?", 1)[1].split("&") if "?" in url else []:
                    k, _, v = kv.partition("=")
                    if k in TOKEN_KEYS:
                        q[k] = v
                if q.get("abc"):
                    _merge(groups, q["abc"], q, mt)
            # ② 隐藏表单 / JS 变量：整页同一会话，单独成组
            hidden = {}
            for k in TOKEN_KEYS:
                mm = re.search(rf'name="{k}"\s+value="([^"]+)"', text) or \
                     re.search(rf"var\s+{k}\s*=\s*'([^']+)'", text)
                if mm:
                    hidden[k] = mm.group(1)
            if hidden.get("abc"):
                _merge(groups, hidden["abc"], hidden, mt)
        return groups

    groups = scan(recent)
    if not groups:
        groups = scan(files)
    out = []
    for abc, g in groups.items():
        cand = {**g["tokens"], "abc": abc}
        if _valid_tokens(cand):
            out.append({"tokens": cand, "mtime": g["mtime"]})
    out.sort(key=lambda x: -x["mtime"])
    return out


def load_cached_tokens():
    try:
        with open(TOKEN_FILE) as f:
            d = json.load(f)
        if _valid_tokens(d):
            return d
    except Exception:
        pass
    return None


def save_tokens(tokens):
    _ensure_dirs()
    with open(TOKEN_FILE, "w") as f:
        json.dump(tokens, f)
    os.chmod(TOKEN_FILE, 0o600)


def app_installed():
    return os.path.exists(f"/Applications/{APP_NAME}.app")


def cache_exists():
    return bool(glob.glob(os.path.dirname(os.path.dirname(CACHE_GLOB.replace("/*/*/*", "")) + "/*")))


# ───────────────────────── 令牌获取（带校验与刷新） ─────────────────────────

def tokens_with_refresh(validate_fn, log=lambda s: None):
    """缓存 → 扫缓存 → 拉起 App 等新令牌。validate_fn(tokens) 抛异常即无效。"""
    failed = set()

    cached = load_cached_tokens()
    if cached:
        try:
            validate_fn(cached)
            return cached, "cache"
        except Exception:
            failed.add(cached["abc"])
            log("缓存令牌失效，扫描 App 缓存…")

    for cand in harvest_tokens():
        if cand["tokens"]["abc"] in failed:
            continue
        try:
            validate_fn(cand["tokens"])
            save_tokens(cand["tokens"])
            return cand["tokens"], "harvest"
        except Exception:
            failed.add(cand["tokens"]["abc"])
    log("缓存中无可用令牌，尝试拉起 App 刷新…")

    if app_installed():
        subprocess.run(["open", "-gj", "-a", APP_NAME], capture_output=True)
        deadline = time.time() + 60
        while time.time() < deadline:
            time.sleep(5)
            for cand in harvest_tokens(fresh_days=1):
                if cand["tokens"]["abc"] in failed:
                    continue
                try:
                    validate_fn(cand["tokens"])
                    save_tokens(cand["tokens"])
                    return cand["tokens"], "app-refresh"
                except Exception:
                    failed.add(cand["tokens"]["abc"])
    raise RuntimeError(
        "终端令牌不可用。请打开『慧博智能策略终端』确认已登录后重试；"
        "或配置官网账号：python3 cli.py auth setup")
