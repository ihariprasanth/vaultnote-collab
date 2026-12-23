# vaultnote-collab

A full-stack **Python FastAPI + SQLite FTS5 + React** team knowledge base with **RBAC** (`viewer`, `editor`, `admin`), immutable **revision history with unified diffs**, **full-text search**, and an **admin audit log**.

## Architecture

```mermaid
flowchart LR
    UI["React + Vite Frontend<br/>Auth · Search · Editor · Diff Viewer"] --> API["FastAPI REST API<br/>JWT + RBAC Guards"]
    API --> DB[("SQLite + FTS5<br/>users · notes · note_revisions · audit_log")]
```

## Setup & Tests

Backend:
```bash
pip install -r backend/requirements.txt
uvicorn backend.main:app --reload
pytest backend/tests -v
```

Frontend:
```bash
cd frontend
npm install
npm run dev
npm run build
```

## Deployment Note (Free Tier)

Deploy `backend/` on **Render** (free Web Service; cold starts & ephemeral SQLite) and `frontend/` on **Vercel** or **GitHub Pages** with `VITE_API_URL` pointing to the backend URL.

## License

MIT License — see [LICENSE](LICENSE).
