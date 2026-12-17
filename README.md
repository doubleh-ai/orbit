# doubleh Orbit

Open-source, self-hosted human–agent Living OS across **Work**, **Trips**, **Life**, global multi-timezone scheduling, smart triage, and **one personal assistant across every area** — plus an isolated self-hosted **Ops Console** (`/api/ops/`).

开源可自托管的人机协同 Living OS（工作舱 · 出行舱 · 生活舱 · 全球时区日程 · 三级分诊台 · 跨舱个人伙伴 · 独立运维台）。

Guides / 使用指南 · [和 Navi 说话](docs/agent-delegation.md#和-navi-说话) · [Voice chat & dictation](docs/voice.md) · [Google 日历、文件与邮件](docs/google.md) · [可选服务配置](docs/integrations.md)

## Core Capabilities / 核心能力
- **Areas Cabins / 领域舱**：
  - *Global Convergence*：`Triage 分诊台`（待拍板卡片、60 秒晨间开舱 / 晚间收工仪式、生态桥接同步）、`Schedule 日程与时区`（IANA 双轴时区日程尺、跨时区航班跳变线、待排期任务池、世界时滑块、免登录对外选时页 `/?meet=<token>`、双向 ICS 同步）。
  - *Domain Cabins*：`Work 工作舱`（看板、里程碑、多人协作权限与本地昼夜状态）、`Trips 出行舱`（双时区登机牌、出行雷达与护照效期联动、离线 SVG 动线地图、司机大字卡、多币种 AA 账本、全局 `⌘V` 智能贴单）、`Life 生活舱`（日常节律 + 证照与周期金库）。
- **[Personal assistant / 个人伙伴](docs/agent-delegation.md)** · 由 Navi 统一接手任务、日程、出行和待记费用。可选择动物形象、执行权限和月度预算。旧私聊与圆桌记录保留在历史中。
- **Isolated Ops Console (`/api/ops/`)**：
  - Zero admin endpoints exposed on the public user domain; designed to be reverse-proxied behind SSO/2FA (e.g. Authelia at `https://status.example.com/orbit-ops/`) with `X-Orbit-Ops-Token`.
  - First-account owner claim (`bootstrap` mode automatically locks public sign-ups to `invite_only`), one-time invite codes (`/?invite=<code>`), hot-updated LLM gateway & global monthly spend cap, online consistent SQLite WAL hot backups (`/api/ops/backup.db`), and bridge key rotation.
- **Bilingual, Dual Theme & Offline PWA**：暖白植物纸感 / 曜石深色双主题，零彩色 Emoji，`中 / EN` 零刷新瞬切，支持 PWA 安装与离线只读快照。

## Stack
- Backend: Python 3.12, FastAPI, Uvicorn, Pydantic v2, SQLite (WAL)
- Frontend: React 18 + TypeScript + Vite (`web/`), built to `web/dist` and served by FastAPI

## Quickstart / 本地启动
```bash
python3 -m venv .venv
.venv/bin/pip install fastapi "uvicorn[standard]" pydantic pytest httpx "cryptography>=44"
npm install --prefix web && npm run build --prefix web
ORBIT_DEMO=1 .venv/bin/uvicorn server.app:app --host localhost --port 8095
.venv/bin/python -m pytest -q
```

## Production Environment Variables / 生产环境变量
| Variable | Default | Description |
| :--- | :--- | :--- |
| `ORBIT_DATA_DIR` | `./data` | Persistent SQLite directory (store outside app code dir) |
| `ORBIT_PUBLIC_DOMAIN` | `orbit.local` | Public hostname used in ICS UIDs and invite links |
| `ORBIT_DEMO` | `0` | Must be `0` in production (disables one-click demo login) |
| `ORBIT_COOKIE_SECURE` | `0` | Set to `1` behind HTTPS |
| `ORBIT_INTEGRATIONS_KEY` | *(empty)* | Dedicated Fernet key for [encrypted Ops settings](docs/integrations.md). Without it the integrations panel is read-only. |
| `ORBIT_OPS_TOKEN` | *(empty)* | Required 32+ byte secret injected by the reverse proxy for `/api/ops/*` in production and for audit, snapshots, and backups in demo mode |
| `ORBIT_BRIDGE_KEY` | *(empty)* | Optional fallback key for `POST /api/bridge/prism` (can also be rotated in Ops UI) |
| `ORBIT_LLM_MODEL` | `gpt-6.3-astra` for OpenAI | Set a model served by your gateway. Saved model overrides and native defaults for other providers are preserved. |
| `ORBIT_LLM_API_KEY` | *(empty)* | Optional API key for the selected gateway (also configurable in Ops UI). Set it explicitly for a custom gateway. |

Generic self-hosting templates are provided in [deploy/orbit.service.example](deploy/orbit.service.example) and [deploy/nginx.example.conf](deploy/nginx.example.conf).

## License
Apache-2.0 — see [LICENSE](LICENSE).
