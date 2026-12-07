# doubleh Orbit

人机协同项目管理主控台（项目 · 日程 · 通知 · Personal Agent），部署目标 `orbit.example.com`。
Human–agent project command center: projects, schedule, notifications and personal agents.

## Stack
- Backend: Python 3.12, FastAPI, SQLite (WAL)
- Frontend: React + TypeScript + Vite (`web/`), built to `web/dist` and served by FastAPI
- Bilingual: 中 / EN, instant switch (Alt+L)

## Dev
```
uv venv --python /opt/homebrew/bin/python3.12 .venv
uv pip install --python .venv/bin/python fastapi uvicorn pytest httpx
cd web && npm install && npm run build
.venv/bin/uvicorn server.app:app --host 127.0.0.1 --port 8095
.venv/bin/python -m pytest -q
```

## Data model
Personal-first: every user owns private calendar, notifications and agents.
Projects are private by default; owners invite collaborators per project (owner/editor/viewer).

## Branches
`main` + `dev` only. Work on `dev`.
