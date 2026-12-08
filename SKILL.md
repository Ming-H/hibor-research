---
name: hibor-research
description: 慧博研报摘要引擎——券商研报清单+摘要全文检索（数据源类skill）。输入股票名/代码/主题关键词，输出研报清单（标题/机构/分析师/评级/页数）+每篇千字级摘要，落盘 CSV+Markdown+JSON。双后端：慧博终端全量库(主，复用App登录令牌)+官网(兜底，Keychain凭据)。另支持读取慧博终端自选股。当用户说"查慧博上XX的研报"、"XX有哪些券商研报"、"看看卖方怎么看XX"、"XX研报摘要"、"我的慧博自选股"时使用。不下载PDF原文（PDF走cninfo-disclosure）。
license: Complete terms in LICENSE.txt
---

# 慧博研报 hibor-research 使用指南

## 版本

`1.0.0`（2026-12-08：终端+官网双后端、摘要全文、自选股读取、doctor 自检）

## 技能定位

**invest 族 L2 文档数据层**成员（2026-12-08 收编）——与 cninfo-disclosure 并列：

| 数据源 skill | 覆盖 | 本技能 |
|---|---|---|
| cninfo-disclosure | 研报**清单+PDF直链**（东财） | 研报**摘要内容**（慧博主）+ 全量库 |
| hithink-finance 族 | 行情/财务/估值（结构化） | 券商**观点与逻辑**（非结构化摘要） |
| wallstreetcn-news | 新闻快讯 | 深度研报 |

一句话：**别的源告诉你"有哪些研报"，这个源告诉你"研报里说了什么"。**

## 前置条件

- macOS + 「慧博智能策略终端」App 已安装且登录过（终端路径，零凭据配置）
- 或：官网账号密码（`auth setup` / `auth import-from-app`，存 Keychain）
- 纯标准库 Python 3.9+，无第三方依赖

## 快速用法

```bash
cd ~/.claude/skills/hibor-research/scripts   # work目录: .claude/skills/hibor-research/scripts

# 搜研报（清单+每篇摘要，59篇约35秒）
python3 cli.py search --keyword 宇树科技 --months 6

# 常用变体
python3 cli.py search --keyword 688836 --area code            # 按代码搜
python3 cli.py search --keyword 机器人 --area all --months 12  # 主题全文检索
python3 cli.py search --keyword 中信建投 --area broker         # 按机构搜
python3 cli.py search --keyword 宇树科技 --doc-type 公司调研   # 按栏目筛
python3 cli.py search --keyword 宇树科技 --no-abstract        # 只要清单，秒回

# 自选股（慧博终端默认组，东财补名称）
python3 cli.py watchlist

# 环境自检 / 凭据
python3 cli.py doctor
python3 cli.py auth status
python3 cli.py auth setup            # 手输官网账号密码
python3 cli.py auth import-from-app  # 从慧博App一键导入（推荐）
```

## 参数速查

| 参数 | 取值 | 说明 |
|---|---|---|
| `--keyword` | 任意 | 股票名/代码/机构/主题 |
| `--months` | 1/3/6/12/24 | 时间窗（按分享时间） |
| `--area` | title/company/code/broker/author/rating/all | 搜标题/股票名/代码/机构/作者/评级/综合 |
| `--doc-type` | 公司调研/行业分析/宏观经济/投资策略…（22类） | 研报栏目 |
| `--max-pages` | 默认3 | 每页50条(终端)/10条(官网) |
| `--backend` | auto/terminal/web | auto=终端优先官网兜底 |
| `--output` | 目录 | 默认 `~/Documents/work/finance-analysis/慧博研报/` |

## 输出

- **CSV**（utf-8-sig，Excel 直开）+ **Markdown**（人读，含全部摘要）+ **JSON**（结构化）
- 落盘：`finance-analysis/慧博研报/{关键词}_近{N}月_慧博研报_{YYYYMMDD}.{csv,md,json}`
- stdout 返回 JSON（count/files/前20条精简行），Agent 消费 stdout、深读 md

## 数据模型（16字段）

title/broker/authors/date/rating/pages/size_kb/category/industry/stock_name/stock_code/sharer/source/web_url/did/abstract

注意：`date` 是**分享时间**前10位；报告发布日在标题尾部 `-YYMMDD`。

## 退出码

`0` 成功 ｜ `2` 无结果 ｜ `3` 需要鉴权（开App登录 / auth setup）｜ `4` 网络或WAF ｜ `5` 页面结构变化需更新解析器

## 边界与红线（务必遵守）

- **不提供 PDF 原文**（免费版每日1篇且账号已到期）——要 PDF 走 `cninfo-disclosure` 的 research 模块（东财直链）
- **官网库小于终端库**（同条件约 21 vs 59 篇），终端独有报告在官网只有空壳——属正常，非会话失效
- 终端路径依赖 App 已登录；令牌过期时 CLI 会自动拉起 App 刷新（后台，不抢焦点）
- 个人低频使用：单并发、0.5s 间隔、单次详情上限 300 篇；**不批量、不镜像、不绕授权**
- 摘要版权归慧博与原券商，输出仅供个人研究；引用时标注"来源：慧博"
- 同会话同关键词结果直接读已落盘文件，不重复请求

## 故障排查

| 症状 | 处置 |
|---|---|
| `mb404`（令牌过期） | 打开慧博App确认登录 → 重跑；或 `--backend web` |
| `mbbusy` | 令牌参数错位或限流，稍等重试；持续则 `doctor` 诊断 |
| 官网摘要 ~160 字截断 | 会话失效，自动重登一次；仍失败则 `auth setup` |
| 退出码 5 | 慧博改版，需更新解析器（改 `scripts/hibor_client.py` 锚点 + fixtures） |
