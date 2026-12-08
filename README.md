# hibor-research · 慧博研报摘要引擎

> 券商研报**清单 + 千字级摘要**一键检索 —— 慧博全量库（终端令牌复用）为主，官网兜底，自选股直读。

**别人告诉你"有哪些研报"，这个 skill 告诉你"研报里说了什么"。**

## 为什么需要它

慧博（hibor.com.cn）聚合了全市场券商研报，但只在 Mac 客户端里好用，且免费账号无法批量浏览摘要。本 skill 把「关键词 → 研报清单 + 每篇摘要全文（CSV/MD/JSON）」变成一条命令，供人或 AI Agent 直接消费——是 invest 技能族 L2 文档数据层的**研报观点源**（与 cninfo-disclosure 的 PDF 底座并列；L1 为官方结构化数据）。

## 功能

| 命令 | 功能 | 实测 |
|---|---|---|
| `search` | 关键词搜研报：清单+评级+分析师+**摘要全文** | 宇树科技·近6月 = **59 篇全取，0 错误，35 秒** |
| `watchlist` | 读慧博终端**自选股**（默认组），东财补名称 | 13 只秒读 |
| `doctor` | 环境自检：App/缓存/令牌/凭据 | 4 项全绿 |
| `auth` | 官网凭据管理（Keychain），支持**从 App 一键导入** | ✓ |

**搜索维度**：标题/股票名/代码/机构/作者/评级/综合（`--area`）× 22 个研报栏目（`--doc-type`）× 时间窗 1–24 月。每篇输出 16 字段：标题、机构、作者、日期、评级、页数、大小、栏目、行业、股票、分享者、官网链接、摘要全文等。

## 双后端架构

```
                    ┌─ 主：慧博终端 sys.hibor.com.cn（全量库）
cli.py search ──────┤   鉴权：复用 App 登录后写在 WebKit 缓存里的 URL 会话令牌
                    │   （App 装着+登录过即可，零账号配置；过期自动拉起 App 刷新）
                    └─ 兜底：官网 www.hibor.com.cn（缩水库 ~1/3）
                        鉴权：账号密码 → macOS Keychain（可从 App 一键导入）
```

两后端输出**逐字一致**的摘要（有单测锁定），终端独有报告自动降级为"仅元数据"。

## 快速开始

```bash
git clone https://github.com/Ming-H/hibor-research.git
cd hibor-research/scripts

python3 cli.py doctor                          # 环境自检
python3 cli.py search --keyword 宇树科技        # 搜研报（清单+摘要）
python3 cli.py watchlist                       # 我的自选股
```

要求：macOS 13+ / Python 3.9+（**纯标准库，零依赖**）；装有「慧博智能策略终端」App 且登录过（终端路径）；或 `python3 cli.py auth import-from-app` 配置官网兜底。

输出落盘 `finance-analysis/慧博研报/`（可用 `--output` 改）。

## 慧博 App 功能全景（skill 只取了可白嫖的最优子集）

| 模块 | 状态 | 本 skill |
|---|---|---|
| 研报全库搜索 + 摘要 | ✅ 可用 | ⭐ 主功能 |
| 自选股 + 分组 | ✅ 可用 | ⭐ watchlist |
| PDF 阅读/下载 | ⚠️ 免费版 1 篇/日 | ✗（走 cninfo-disclosure） |
| 估值 Band / 盈利预测 / 财务分析 / AI问答 / EDB | ❌ 门控（需正式版） | ✗（走 hithink-finance） |
| 产业链图谱 / 资金流向 / 业绩预告 | 未验证 | ✗ |

## 安全与合规

- 令牌/密码**永不**出现在日志、stdout、落盘文件（统一 `mask()`，有单测）
- 官网凭据只存 macOS Keychain；令牌缓存 0600 权限
- 不逆向 App、不绕授权、单并发 0.5s 限速、单次 ≤300 详情——个人低频研究使用
- 摘要版权归慧博与原券商，输出仅供个人研究

## 开发

```bash
cd scripts
python3 -m unittest discover -s tests   # 17 项离线单测（fixtures 已脱敏）
python3 cli.py doctor                   # 线上自检
```

技术细节（端点/解析锚点/踩坑记录）见代码注释与技术方案文档。主要踩坑：终端令牌参数必须按 `abc,def,vidd,keyy,xyz,op` 顺序拼接（顺序错会被 mbbusy 拒）；`%26keyy` 会被大小正则误读成 26K；官网 `ncid` 一次性且三个请求头缺一不可。

## License

MIT（见 LICENSE.txt）。数据归慧博资讯所有，本工具仅做个人研究检索。
