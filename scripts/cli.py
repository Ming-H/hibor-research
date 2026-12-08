#!/usr/bin/env python3
"""
hibor-research CLI

用法：
  cli.py search --keyword 宇树科技 [--months 6] [--area title|company|code|broker|author|all]
                [--doc-type 公司调研] [--max-pages 3] [--backend auto|terminal|web]
                [--no-abstract] [--output DIR] [--json]
  cli.py watchlist            # 读终端自选股（默认组），东财补名称行情
  cli.py auth setup|status|logout
  cli.py doctor               # 环境自检

退出码：0 成功 ｜ 2 无结果 ｜ 3 需要鉴权 ｜ 4 网络/WAF ｜ 5 解析失败
"""

import argparse
import getpass
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import auth                        # noqa: E402
import output as out_mod           # noqa: E402
from hibor_client import (         # noqa: E402
    AuthNeeded, DOC_TYPE_MAP, HiborError, NetworkError, ParseError,
    TerminalBackend, TerminalRejected, TokenExpired, WebBackend,
    WebContentMissing, WebSessionExpired, mask, normalize)


def _err(msg, code):
    print(mask(msg), file=sys.stderr)
    sys.exit(code)


# ───────────────────────── 后端装配 ─────────────────────────

def make_terminal(allow_refresh=True, log=lambda s: None):
    def validate(tokens):
        TerminalBackend(tokens).validate()
    try:
        tokens, origin = auth.tokens_with_refresh(validate, log=log) \
            if allow_refresh else (_manual_check(), "direct")
        return TerminalBackend(tokens), origin
    except RuntimeError as e:
        raise AuthNeeded(str(e))
    except (TokenExpired, TerminalRejected, NetworkError):
        raise AuthNeeded("终端令牌不可用")


def _manual_check():
    t = auth.load_cached_tokens()
    if not t:
        raise AuthNeeded("无缓存令牌")
    return t


def make_web():
    account = auth.keychain_account()
    if not account or not auth.keychain_get(account):
        raise AuthNeeded("未配置官网账号。请运行: python3 cli.py auth setup")
    wb = WebBackend(account, auth.keychain_get(account))
    wb.login()
    return wb


# ───────────────────────── search ─────────────────────────

def cmd_search(args):
    backend = None
    origin = ""
    if args.backend in ("auto", "terminal"):
        try:
            backend, origin = make_terminal(
                allow_refresh=True,
                log=lambda s: print(mask(s), file=sys.stderr))
        except AuthNeeded as e:
            if args.backend == "terminal":
                _err(str(e), 3)
            print(f"[hibor] 终端路径不可用（{mask(e)}），转官网兜底", file=sys.stderr)
    if backend is None:
        try:
            backend = make_web()
        except (AuthNeeded, WebSessionExpired) as e:
            _err(str(e), 3)
        except NetworkError as e:
            _err(str(e), 4)

    doc_type = str(DOC_TYPE_MAP.get(args.doc_type, args.doc_type))
    try:
        rows, truncated = backend.search(
            args.keyword, area=args.area, months=args.months,
            doc_type=doc_type, max_pages=args.max_pages)
    except (TokenExpired, TerminalRejected) as e:
        _err(f"终端令牌问题：{e}。请打开慧博终端重新登录后重试", 3)
    except WebSessionExpired:
        _err("官网会话失效且重登失败，请 auth setup 重新录入", 3)
    except NetworkError as e:
        _err(str(e), 4)
    except ParseError as e:
        _err(f"页面结构变化，需更新解析器：{e}", 5)

    if not rows:
        _err(f"『{args.keyword}』无结果（尝试换关键词/加长时间范围/area=all）", 2)

    # 按标题精确去重（同报告多人分享），保留分享时间早的
    seen = {}
    for r in rows:
        k = r["title"]
        if k not in seen or (r.get("share_time") or r.get("date") or "") < \
                (seen[k].get("share_time") or seen[k].get("date") or ""):
            seen[k] = r
    rows = list(seen.values())

    errors = []
    if not args.no_abstract:
        for r in rows:
            try:
                if backend.source == "terminal":
                    d = backend.detail(r["enc_id"])
                else:
                    d = backend.detail(r["web_hex"])
                r.update(normalize(r, d, backend.source))
            except WebContentMissing as e:
                r.update(normalize(r, {}, backend.source))
                errors.append(mask(f"{r['title'][:30]}…: {e}"))
            except (TokenExpired, TerminalRejected) as e:
                r.update(normalize(r, {}, backend.source))
                errors.append(mask(f"{r['title'][:30]}…: {e}"))
            except (WebSessionExpired, AuthNeeded):
                raise
            except (NetworkError, ParseError) as e:
                r.update(normalize(r, {}, backend.source))
                errors.append(mask(f"{r['title'][:30]}…: {e}"))
    else:
        for r in rows:
            r.update(normalize(r, {}, backend.source))

    meta = {"keyword": args.keyword, "months": args.months, "area": args.area,
            "backend": backend.source, "origin": origin,
            "truncated": truncated, "errors": errors}
    files = out_mod.save(rows, meta, args.output)

    slim = [{k: r.get(k, "") for k in
             ("title", "broker", "date", "rating", "stock_name", "web_url")}
            for r in rows[:20]]
    payload = {"success": True, **{k: v for k, v in meta.items()},
               "count": len(rows),
               "files": files,
               "rows": slim,
               "next": "读取 md 文件获取全部摘要"}
    print(json.dumps(payload, ensure_ascii=False, indent=1) if not args.json
          else json.dumps(payload, ensure_ascii=False))


# ───────────────────────── watchlist ─────────────────────────

def cmd_watchlist(args):
    try:
        tb, origin = make_terminal()
    except AuthNeeded as e:
        _err(f"自选股需要终端路径。{e}", 3)
    try:
        codes = tb.watchlist()
    except (TokenExpired, TerminalRejected) as e:
        _err(str(e), 3)
    except (ParseError, NetworkError) as e:
        _err(str(e), 5 if isinstance(e, ParseError) else 4)

    stocks = [{"code": c} for c in codes]
    # 东财补名称/行情（尽力而为：批量接口 → suggest 逐只兜底）
    import time as _t
    import urllib.request
    try:
        secids = ",".join(("1." if c[0] in "569" else "0.") + c for c in codes)
        url = (f"https://push2.eastmoney.com/api/qt/ulist.np/get?secids={secids}"
               f"&fields=f12,f14,f2,f3&fltt=2&invt=2")
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        d = json.loads(urllib.request.urlopen(req, timeout=10).read())
        byc = {it["f12"]: it for it in d["data"]["diff"]}
        stocks = [{"code": c, "name": byc.get(c, {}).get("f14", ""),
                   "price": byc.get(c, {}).get("f2", ""),
                   "pct": byc.get(c, {}).get("f3", "")} for c in codes]
    except Exception:
        for s in stocks:
            try:
                _t.sleep(0.15)
                u = ("https://searchapi.eastmoney.com/api/suggest/get?input="
                     f"{s['code']}&type=14&count=1")
                r = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"})
                dj = json.loads(urllib.request.urlopen(r, timeout=8).read())
                items = dj.get("QuotationCodeTable", {}).get("Data") or []
                if items:
                    s["name"] = items[0].get("Name", "")
            except Exception:
                pass
    print(json.dumps({"success": True, "source": "terminal:" + origin,
                      "count": len(stocks), "rows": stocks}, ensure_ascii=False, indent=1))


# ───────────────────────── auth / doctor ─────────────────────────

def cmd_auth(args):
    if args.auth_cmd == "setup":
        account = input("慧博账号(手机号/邮箱): ").strip()
        password = getpass.getpass("密码(输入不回显): ")
        auth.keychain_set(account, password)
        auth.save_account_name(account)
        print("✓ 已写入 Keychain。可用 doctor 验证登录。")
    elif args.auth_cmd == "status":
        print(f"App 安装: {'是' if auth.app_installed() else '否'}")
        print(f"缓存令牌: {'有' if auth.load_cached_tokens() else '无(下次自动扫)'}")
        acct = auth.keychain_account()
        print(f"官网账号: {acct if acct and auth.keychain_get(acct) else '未配置'}")
    elif args.auth_cmd == "logout":
        auth.keychain_delete()
        for f in (auth.TOKEN_FILE, auth.WEB_SESSION_FILE):
            if os.path.exists(f):
                os.remove(f)
        print("✓ 已清除本机凭据（Keychain + 令牌缓存）")


def cmd_doctor(args):
    checks = []
    checks.append(("App 安装", auth.app_installed(),
                   "未安装则终端路径不可用，仅剩官网" if not auth.app_installed() else ""))
    import glob
    has_cache = bool(glob.glob(auth.CACHE_GLOB))
    checks.append(("WebKit 缓存目录", has_cache,
                   "打开 App 浏览任一页面以生成缓存" if not has_cache else ""))
    token_state = "无"
    if has_cache:
        cands = auth.harvest_tokens()
        token_state = f"扫到 {len(cands)} 组候选" if cands else "未扫到令牌"
        if cands:
            try:
                TerminalBackend(cands[0]["tokens"]).validate()
                token_state += "，最新一组有效 ✓"
            except Exception as e:
                token_state += f"，最新一组无效（{mask(type(e).__name__)}）——请打开 App 登录"
    checks.append(("终端令牌", bool("有效" in token_state or "扫到" in token_state), token_state))
    acct = auth.keychain_account()
    web_ok = bool(acct and auth.keychain_get(acct))
    checks.append(("官网凭据(Keychain)", web_ok,
                   "" if web_ok else "未配置；终端路径可用时不需要"))
    print("hibor-research doctor")
    for name, ok, note in checks:
        mark = "✓" if ok else "⚠"
        line = f"  {mark} {name}: {note or 'OK'}"
        print(mask(line))


# ───────────────────────── main ─────────────────────────

def main():
    p = argparse.ArgumentParser(prog="hibor-research")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("search")
    s.add_argument("--keyword", required=True)
    s.add_argument("--months", type=int, default=6)
    s.add_argument("--area", default="title",
                   choices=["title", "company", "code", "broker", "author", "all"])
    s.add_argument("--doc-type", default="0")
    s.add_argument("--max-pages", type=int, default=3)
    s.add_argument("--backend", default="auto", choices=["auto", "terminal", "web"])
    s.add_argument("--no-abstract", action="store_true")
    s.add_argument("--output")
    s.add_argument("--json", action="store_true")

    w = sub.add_parser("watchlist")

    a = sub.add_parser("auth")
    a.add_argument("auth_cmd", choices=["setup", "status", "logout"])

    sub.add_parser("doctor")

    args = p.parse_args()
    try:
        if args.cmd == "search":
            cmd_search(args)
        elif args.cmd == "watchlist":
            cmd_watchlist(args)
        elif args.cmd == "auth":
            cmd_auth(args)
        elif args.cmd == "doctor":
            cmd_doctor(args)
    except AuthNeeded as e:
        _err(str(e), 3)
    except NetworkError as e:
        _err(str(e), 4)
    except HiborError as e:
        _err(str(e), 5)
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
