#!/usr/bin/env python3
"""输出三件套：CSV(utf-8-sig) + Markdown + JSON。永不写入令牌/密码。"""

import csv
import datetime
import json
import os

COLUMNS = ["title", "broker", "authors", "date", "rating", "pages", "size_kb",
           "category", "industry", "stock_name", "stock_code", "sharer",
           "source", "web_url", "did", "abstract"]


def _slug(keyword):
    keep = [c for c in keyword if c.isalnum() or c in "_-"]
    s = "".join(keep)
    return s[:40] or "result"


def default_output_dir():
    return os.path.expanduser("~/Documents/work/finance-analysis/慧博研报")


def save(rows, meta, out_dir=None):
    out_dir = out_dir or default_output_dir()
    os.makedirs(out_dir, exist_ok=True)
    stamp = datetime.date.today().strftime("%Y%m%d")
    base = os.path.join(out_dir, f"{_slug(meta['keyword'])}_近{meta['months']}月_慧博研报_{stamp}")

    # CSV
    with open(base + ".csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)

    # MD
    with open(base + ".md", "w", encoding="utf-8") as f:
        f.write(f"# 慧博研报 · {meta['keyword']}（近 {meta['months']} 月）\n\n")
        f.write(f"> 来源：{meta['backend']} ｜ 共 {len(rows)} 篇 ｜ "
                f"生成：{datetime.datetime.now():%Y-%m-%d %H:%M}"
                f"{' ｜ ⚠️已截断' if meta.get('truncated') else ''}\n\n")
        for i, r in enumerate(rows, 1):
            f.write(f"## {i}. {r['title']}\n\n")
            meta_line = " ｜ ".join(x for x in [
                r["broker"], r["date"], (r["rating"] or "").strip(),
                f"{r['pages']}页" if r["pages"] else "",
                f"{r['stock_name']}({r['stock_code']})" if r["stock_code"] else "",
            ] if x)
            f.write(f"`{meta_line}`\n\n" if meta_line else "\n")
            if r.get("web_url"):
                f.write(f"[官网详情]({r['web_url']})\n\n")
            if r.get("abstract"):
                f.write(r["abstract"] + "\n\n")
            f.write("---\n\n")

    # JSON
    with open(base + ".json", "w", encoding="utf-8") as f:
        json.dump({"meta": {**meta, "count": len(rows)}, "rows": rows},
                  f, ensure_ascii=False, indent=1)

    return {"csv": base + ".csv", "md": base + ".md", "json": base + ".json"}
