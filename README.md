# 数值日拆

每天自动更新的游戏数值拆解 + 可复现玩法设计专栏。

- 线上地址：https://xuehai3-cyber.github.io/numeric-daily/
- 每天由 GitHub Actions 自动生成一期（cron 一天三次，已生成则跳过；关机也照跑）：
  1. 选题：从 `data/queue.json` 的游戏池 × 数值小点池按日期轮换，自动跳过已写过的组合
  2. 采集：AI 提候选来源 + Bing 搜索，抓取公开网页原文（抓不到就报错退出，不编造）
  3. 写作：AI 严格基于抓到的原文写「今日拆解」，再设计一个「今日可复现玩法」（完整规则文档）
  4. 发布：落盘 `data/entries/<日期>.json`，重渲染 `index.html` 与 `entries/<日期>.html`，自动提交推送

## 数据纪律

- 拆解里的具体数字必须出自抓到的来源原文并标 `[来源n]`，页面自动变成可点的角标，指向文末来源列表
- 来源里没有的数字不许写；推演必须明确标注
- 玩法里的数字是「设计值」（原创玩法设计），与真实拆解数据分开

## 目录

```
data/queue.json            题目池（游戏清单 + 数值小点类型），随时可改
data/entries/<日期>.json   每日条目数据
entries/<日期>.html        每日条目页面
index.html                 首页（自动重生成）
assets/style.css           样式
scripts/generate.py        生成管线（选题/采集/写作/渲染）
.github/workflows/daily.yml 云端定时任务
```

## 本地运行

```bash
python scripts/generate.py                       # 生成今天（北京时间）的条目，已存在则跳过
python scripts/generate.py --date 2026-12-20 --force
```

依赖：`pip install requests beautifulsoup4 markdown`。
API key：环境变量 `ZHIPU_API_KEY`；本地缺省回退读 `~/.claude/settings.json` 里 `ANTHROPIC_AUTH_TOKEN`（智谱 bigmodel 端点）。

## 云端手动触发

```bash
gh workflow run daily.yml -R xuehai3-cyber/numeric-daily
gh run list -R xuehai3-cyber/numeric-daily --limit 5
```

## 设计

主题「G1 夜巷喷漆」：深灰水泥墙底 + 荧光绿主色 #c6ff2e + 荧光粉/青点缀，样式全在 `assets/g1.css`。

- `index.html` 首页：大标题 + 期号、往期卡片、工具箱入口、四步方法、纪律横条
- `entries/<日期>.html` 条目页：今日拆解 / 可复现玩法 / 来源
- `dex.html` 数值图鉴（交互）：左列表可搜可筛，右侧数据面板（引用来源 / 角标数 / 字数条）+ 拆解 / 玩法 / 来源三个页签
- `cards.html` 玩法卡牌库（交互）：每期一张玩法卡，可搜索、可收藏（localStorage）、点开弹层看规则
- 交互脚本 `assets/app.js`（无依赖）；数据 JSON 内嵌在 dex/cards 页里，由 `scripts/generate.py` 每次渲染时生成

## 改题池

编辑 `data/queue.json` 的 `games` / `point_types` 并提交推送，下一次运行生效。
