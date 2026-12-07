# doubleh Orbit

人机协同主控台（工作项目 · 出行规划 · 生活日常 · 全球时区日程 · 分诊通知 · 五席 Personal Agent），部署目标 `orbit.example.com`。
Human–agent command center across Work, Trips, Life, global multi-timezone scheduling, smart triage, and a 5-seat Personal Agent crew.

## Architecture / 核心能力
- **Areas 领域舱**：全局收束层（`Triage 分诊台`、`Schedule 日程与时区`）+ 领域隔离舱（`Work 工作舱`、`Trips 出行舱` 航旅级双时区登机牌、订单智能导入与出行雷达/航班查询、`Life 生活舱`）+ `Companions 五席伙伴`。
- **Global Timezones / 全球时区**：标准 IANA 时区引擎（DST 自动夏令时）、双轴时区日程尺、跨国协作者本地昼夜胶囊、黄金重叠窗口（Golden Overlap）与标准 ICS 日历订阅流。
- **5-Seat Companions / 五席动物伙伴**：`Navi / Tempo / Forge / Roam / Scout`，完整接入 `Prism Studio` 17 种动物 × 3 种艺术材质（`matte` 哑光微雕 / `print` 专色版画 / `planar` 几何切面），支持自治档位切换与可撤销草拟落盘。
- **Personal-First + Sharing**：个人日程、通知、额度与 Agent 绝对私有；单个项目或行程可按 `owner / editor / viewer` 邀请协作者/旅伴，SSE 实时同步。
- **Bilingual & Theme / 双语与视觉**：Prism 家族暖白植物纸感 / 曜石深色双主题，零彩色 Emoji，支持 `中 / EN`（`Alt+L`）零刷新瞬切。

## Stack
- Backend: Python 3.12, FastAPI, Uvicorn, Pydantic v2, SQLite (WAL)
- Frontend: React 18 + TypeScript + Vite (`web/`), built to `web/dist` and served by FastAPI

## Quickstart / 本地启动
```bash
uv venv --python /opt/homebrew/bin/python3.12 .venv
uv pip install --python .venv/bin/python fastapi uvicorn pytest httpx
npm install --prefix web && npm run build --prefix web
ORBIT_DEMO=1 .venv/bin/uvicorn server.app:app --host 127.0.0.1 --port 8095
.venv/bin/python -m pytest -q
```

## Branches
`main` + `dev` only. Active development stays on `dev`.
