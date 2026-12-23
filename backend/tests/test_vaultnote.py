"""Integration tests for VaultNote RBAC, FTS5 search, revision diffs, and audit log."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi.testclient import TestClient


def _client(tmp_path: Path) -> TestClient:
    os.environ["DATABASE_URL"] = f"sqlite:///{(tmp_path / 'vn.db').as_posix()}"
    os.environ["JWT_SECRET"] = "test-vn-secret-12345"
    import importlib
    import backend.main as mod

    importlib.reload(mod)
    mod.init_db()
    return TestClient(mod.app)


def test_rbac_fts_and_revisions(tmp_path: Path) -> None:
    c = _client(tmp_path)
    admin_tok = c.post("/auth/register", json={"username": "boss", "password": "Password123!", "role": "admin"}).json()["access_token"]
    editor_tok = c.post("/auth/register", json={"username": "writer", "password": "Password123!", "role": "editor"}).json()["access_token"]
    viewer_tok = c.post("/auth/register", json={"username": "reader", "password": "Password123!", "role": "viewer"}).json()["access_token"]

    # Viewer cannot create
    assert c.post("/notes", json={"title": "Nope", "content": "blocked"}, headers={"Authorization": f"Bearer {viewer_tok}"}).status_code == 403

    # Editor creates and updates
    n = c.post("/notes", json={"title": "Kubernetes Runbook", "content": "Check pods\nRestart deployment"}, headers={"Authorization": f"Bearer {editor_tok}"})
    assert n.status_code == 201
    nid = n.json()["id"]

    u = c.put(f"/notes/{nid}", json={"title": "Kubernetes Runbook", "content": "Check pods\nInspect logs\nRestart deployment"}, headers={"Authorization": f"Bearer {editor_tok}"})
    assert u.status_code == 200 and u.json()["version"] == 2

    # FTS5 full-text search
    found = c.get("/notes?q=Inspect", headers={"Authorization": f"Bearer {viewer_tok}"}).json()
    assert len(found) == 1 and found[0]["id"] == nid

    # Revision diff
    revs = c.get(f"/notes/{nid}/revisions", headers={"Authorization": f"Bearer {viewer_tok}"}).json()
    assert len(revs["revisions"]) == 2
    assert "+Inspect logs" in revs["latest_diff"]

    # Editor cannot delete; admin can
    assert c.delete(f"/notes/{nid}", headers={"Authorization": f"Bearer {editor_tok}"}).status_code == 403
    assert c.delete(f"/notes/{nid}", headers={"Authorization": f"Bearer {admin_tok}"}).status_code == 204
    assert len(c.get("/audit", headers={"Authorization": f"Bearer {admin_tok}"}).json()) == 3
