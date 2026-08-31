# PulseBet

PulseBet 是一个可本地运行的实时虚拟行情交易竞猜平台 MVP。项目使用本地 CSV 行情回放，通过 FastAPI + WebSocket 提供实时行情、赔率、下单和自动结算，前端使用 React + Vite 构建交易终端。

> 仅用于产品原型、技术演示和赔率模型研究，不连接真实交易所，不涉及真实资金。

## 1. 功能概览

- 实时回放 BTCUSD、ETHUSD、NOVAUSD 三个虚拟行情标的。
- 左侧显示实时价格曲线，右侧提供 Beats / Steps 下单面板。
- Beats：用户选择价格区间和时间窗口，行情在窗口内触达区间即中奖。
- Steps：用户只选择上涨/下跌和期限，到期后根据最终价格自动落入结算区间。
- 实时赔率计算、赔率锁定、余额校验和自动结算。
- 订单抽屉显示未结算订单、结算结果和到期剩余时间。
- 右上角 `RISK LAB`：独立的庄家视角页面，逐笔分析用户订单的赔率、隐含胜算、最大赔付、实时重估概率和庄家盈亏。
- 历史行情研究、静市/冲击行情识别以及 STEPS / BEATS 回测。
- NOVAUSD 专门包含完全静止行情和静默后快速拉升/砸盘行情，用于验证极端状态下的赔率表现。

## 2. 环境要求

建议使用以下版本：

```text
Python 3.11+
Node.js 18+
npm 9+
Git
```

检查环境：

```bash
python3 --version
node --version
npm --version
git --version
```

## 3. 下载项目

从 GitHub 下载：

```bash
git clone https://github.com/J7J7J7J7/Gamble20260831.git
cd Gamble20260831
```

如果代码已经在本地，则直接进入项目目录：

```bash
cd /Users/theta/Documents/gamble
```

## 4. 本地启动后端

在项目根目录执行：

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

启动 FastAPI 服务：

```bash
PYTHONPATH=. uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

后端地址：

```text
API：http://127.0.0.1:8000
Swagger：http://127.0.0.1:8000/docs
OpenAPI：http://127.0.0.1:8000/openapi.json
```

后端启动时会自动：

- 初始化 SQLite 数据库 `backend/market.db`
- 创建 `demo` 用户
- 载入 `backend/data/` 下的 CSV 行情
- 启动实时行情回放和订单结算服务

demo 用户初始虚拟余额为：

```text
100,000 credits
```

## 5. 本地启动前端

另开一个终端，在项目根目录执行：

```bash
cd frontend
npm install
npm run dev
```

打开：

```text
http://localhost:5173
```

Vite 已配置以下代理：

```text
/api -> http://127.0.0.1:8000
/ws  -> ws://127.0.0.1:8000
```

## 6. 重新生成演示行情

项目已经包含以下行情文件：

```text
backend/data/btcusd.csv
backend/data/ethusd.csv
backend/data/novausd.csv
```

如需重新生成：

```bash
cd backend
python generate_demo.py
```

生成器会覆盖上述 CSV 文件：

- BTCUSD / ETHUSD：普通波动行情。
- NOVAUSD：包含多段完全不变价格区间，以及两次快速拉升和两次快速砸盘。

## 7. 测试和生产构建

运行后端测试：

```bash
cd backend
PYTHONPATH=. .venv/bin/pytest -q
```

构建前端：

```bash
cd frontend
npm run build
```

预览前端生产构建：

```bash
npm run preview
```

## 8. 赔率模型说明

平台采用含本金赔率：

```text
用户中奖返还 = stake × odds
用户净利润 = stake × (odds - 1)
```

平台优势固定为 8%：

```text
house_edge = 8%
fair_odds = 1 / P
offered_odds = (1 - house_edge) / P
```

其中 `P` 是模型计算的中奖概率。

行情统计使用实时收益率、漂移率和实现波动率：

```text
r_i = price_i / price_(i-1) - 1
μ = Σr_i / ΣΔt_i
σ = √[Σ(r_i - μ×Δt_i)² / ΣΔt_i]
```

Beats 是路径触达型产品，使用时间窗口内的触达概率；Steps 是到期价格区间型产品，使用期限终点的收益分布概率。用户下单时，后端会重新校验报价并锁定赔率，前端传来的旧赔率不会直接用于结算。

## 9. 主要 API

```text
GET  /api/market/symbols
GET  /api/market/latest/{symbol}
GET  /api/market/stats/{symbol}
GET  /api/beats/{symbol}
GET  /api/steps/{symbol}
GET  /api/odds/{symbol}

POST /api/beats/order
POST /api/steps/order
GET  /api/orders
GET  /api/orders/{order_id}

GET  /api/research/{symbol}
POST /api/research/backtest
GET  /api/risk/orders

POST /api/replay/start
POST /api/replay/pause
POST /api/replay/restart
```

WebSocket：

```text
ws://127.0.0.1:8000/ws/market
ws://127.0.0.1:8000/ws/orders
ws://127.0.0.1:8000/ws/account
```

## 10. 项目结构

```text
.
├── backend/
│   ├── app/
│   │   ├── main.py       # FastAPI 路由和订单接口
│   │   ├── market.py     # CSV 行情和实时统计
│   │   ├── odds.py       # Beats / Steps 赔率引擎
│   │   ├── products.py   # 产品规则和结算规则
│   │   ├── realtime.py   # 行情回放和自动结算
│   │   ├── research.py   # 数据研究和回测
│   │   ├── risk.py       # 庄家视角订单风险分析
│   │   └── db.py         # SQLite 数据模型
│   ├── data/             # CSV 行情数据
│   ├── generate_demo.py  # 演示行情生成器
│   └── tests/            # 后端业务测试
├── frontend/
│   ├── src/App.tsx       # React 页面和交互
│   ├── src/styles.css    # 终端样式
│   ├── package.json
│   └── vite.config.ts
├── .gitignore
└── README.md
```

## 11. 常见问题

### 页面显示行情未加载

确认后端已经启动，并检查：

```bash
curl http://127.0.0.1:8000/api/market/symbols
```

如果返回 JSON，说明后端 API 正常，刷新前端页面即可。

### 端口被占用

查看端口：

```bash
lsof -i :8000
lsof -i :5173
```

可以停止占用端口的进程，或者修改启动端口。修改后端端口时，需要同步修改 `frontend/vite.config.ts` 中的代理地址。

### Beats 下单提示报价失效

这是后端的报价保护机制。行情刷新后，旧的价格区间或赔率可能已经失效。刷新页面，重新选择最新报价即可。

### 重置本地账户和订单

先停止后端，再删除本地数据库：

```bash
rm backend/market.db
```

下一次启动后端时会自动重新创建 demo 用户和初始余额。该命令只删除本地演示数据库，不会删除行情 CSV 或源代码。

## 12. 上传到 GitHub

如果 GitHub 仓库已经存在：

```bash
git add .
git commit -m "Build PulseBet virtual market MVP"
git branch -M main
git remote add origin https://github.com/<你的用户名>/Gamble20260831.git
git push -u origin main
```

如果已经配置过 `origin`：

```bash
git add .
git commit -m "Build PulseBet virtual market MVP"
git push -u origin main
```

使用 GitHub CLI 创建公开仓库并上传：

```bash
gh auth login
gh repo create <你的用户名>/Gamble20260831 --public --source=. --remote=origin --push
```

## 13. 本地完整启动命令速查

终端一：

```bash
cd backend
source .venv/bin/activate
PYTHONPATH=. uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

终端二：

```bash
cd frontend
npm install
npm run dev
```

浏览器打开：

```text
http://localhost:5173
```
