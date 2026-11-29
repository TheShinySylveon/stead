"""Read-only task data shared by the CLI and cockpit."""

from __future__ import annotations

from pathlib import Path

from ctx import db, objects


def task_list_rows(root: Path, project: str | None = None, status: str | None = None,
                   sort: bool = False) -> list[dict]:
    db.require_db(root)
    query = "SELECT id, status, project, title FROM tasks"
    clauses, params = [], []
    if project:
        proj = objects.find(root, "project", project)
        clauses.append("project = ?")
        params.append(proj[1]["id"] if proj else project)
    if status:
        clauses.append("status = ?")
        params.append(status)
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    if sort:
        query += " ORDER BY title COLLATE NOCASE, status COLLATE NOCASE"
    else:
        query += " ORDER BY id"
    conn = db.connect(root)
    try:
        rows = conn.execute(query, params).fetchall()
    finally:
        conn.close()
    return [
        {"id": r["id"], "title": r["title"], "project": r["project"], "status": r["status"]}
        for r in rows
    ]
