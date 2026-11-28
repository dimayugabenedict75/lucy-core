"""Skills and connectors (tokens are stored encrypted, see lucy/secret_store.py).

Moved out of api.py unchanged (plan item C1). api.py imports this module near its end and includes `router`;
shared names are looked up as `_api.<name>` at call time, so tests that patch api.<name> keep working, and
api.py re-exports every route function under its old name. Import lucy.server.api first, never this module alone.
"""
from fastapi import Depends
from fastapi import HTTPException
from fastapi import Request
import asyncio
import json

from fastapi import APIRouter

from lucy.server import api as _api

router = APIRouter()


@router.get("/api/skills")
async def list_skills(_ = Depends(_api.verify_api_key)):
    """Lists all available skills for the frontend.

    Returns skills with: id, name, trigger, instructions, tools, category, source.
    """
    with _api._db_lock:
        rows = _api._conn.execute(
            "SELECT skill_id, name, trigger, instructions, tools, category, source, "
            "created_at, updated_at FROM skills ORDER BY category, name"
        ).fetchall()
    skills = []
    for row in rows:
        tools_list = []
        if row["tools"]:
            try:
                tools_list = json.loads(row["tools"])
            except (json.JSONDecodeError, TypeError):
                tools_list = []
        skills.append({
            "id": row["skill_id"],
            "name": row["name"],
            "trigger": row["trigger"],
            "instructions": row["instructions"],
            "tools": tools_list,
            "category": row["category"],
            "source": row["source"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        })
    return {"skills": skills}


@router.get("/api/connectors")
async def get_connectors(_ = Depends(_api.verify_api_key)):
    """Returns all connectors with masked tokens."""
    rows = _api._conn.execute(
        "SELECT connector_id, name, token, created_at, updated_at FROM connectors ORDER BY name"
    ).fetchall()
    connectors = []
    for row in rows:
        token = _api._secret_store.resolve(row["token"])
        connectors.append({
            "id": row["connector_id"],
            "name": row["name"],
            "masked_token": _api._mask_token(token) if token else None,
            "has_token": bool(token),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        })
    return {"connectors": connectors}


@router.post("/api/connectors")
async def create_connector(request: Request, _ = Depends(_api.verify_api_key)):
    """Add a new connector. Body: { name, token }"""
    body = await request.json()
    name = body.get("name", "").strip()
    token = body.get("token", "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Connector name is required")
    token = await asyncio.to_thread(_api._secret_store.store_connector_token, name, token)     # G5: encrypted; ref in table
    with _api._db_lock:
        # Adding a name that already exists (e.g. the seeded github / huggingface rows) saves the token on that row.
        _api._conn.execute(
            "INSERT INTO connectors (name, token) VALUES (?, ?) "
            "ON CONFLICT(name) DO UPDATE SET token = excluded.token, "
            "updated_at = strftime('%Y-%m-%d %H:%M:%S', 'now', 'localtime') WHERE excluded.token != ''",
            (name, token),
        )
        _api._conn.commit()
    row = _api._conn.execute(
        "SELECT connector_id, name FROM connectors WHERE name = ?", (name,)
    ).fetchone()
    return {"status": "ok", "id": row["connector_id"], "name": row["name"]}


@router.patch("/api/connectors/{connector_id}")
async def update_connector(connector_id: int, request: Request, _ = Depends(_api.verify_api_key)):
    """Update a connector's token. Body: { token }"""
    body = await request.json()
    token = body.get("token", "").strip()
    row = _api._conn.execute("SELECT name FROM connectors WHERE connector_id = ?", (connector_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Connector not found")
    if token:
        token = await asyncio.to_thread(_api._secret_store.store_connector_token, row["name"], token)   # G5
    else:
        _api._secret_store.delete(_api._secret_store.connector_key(row["name"]))
    with _api._db_lock:
        result = _api._conn.execute(
            "UPDATE connectors SET token = ?, updated_at = strftime('%Y-%m-%d %H:%M:%S', 'now', 'localtime') "
            "WHERE connector_id = ?",
            (token, connector_id),
        )
        _api._conn.commit()
        if result.rowcount == 0:
            raise HTTPException(status_code=404, detail="Connector not found")
    return {"status": "ok", "id": connector_id}


@router.delete("/api/connectors/{connector_id}")
async def delete_connector(connector_id: int, _ = Depends(_api.verify_api_key)):
    """Delete a connector (and its encrypted token, G5)."""
    row = _api._conn.execute("SELECT name FROM connectors WHERE connector_id = ?", (connector_id,)).fetchone()
    if row is not None:
        _api._secret_store.delete(_api._secret_store.connector_key(row["name"]))
    with _api._db_lock:
        result = _api._conn.execute(
            "DELETE FROM connectors WHERE connector_id = ?", (connector_id,)
        )
        _api._conn.commit()
        if result.rowcount == 0:
            raise HTTPException(status_code=404, detail="Connector not found")
    return {"status": "deleted", "id": connector_id}


@router.post("/api/skills/learn")
async def learn_skill(
    request: Request,
    _: bool = Depends(_api.verify_api_key),
):
    """Dynamically learn a new skill from chat.

    Body: { name, trigger, instructions, tools?, category? }
    Inserts into DB, updates cache, immediately available for matching.
    """
    body = await request.json()
    name = body.get("name", "").strip()
    trigger = body.get("trigger", "").strip()
    instructions = body.get("instructions", "").strip()
    tools = body.get("tools", [])
    category = body.get("category", "general")

    if not name or not trigger or not instructions:
        raise HTTPException(
            status_code=400,
            detail="name, trigger, and instructions are required",
        )

    skill = _api._skills_manager.learn_skill(
        name=name,
        trigger=trigger,
        instructions=instructions,
        tools=tools,
        category=category,
        source="learned",
    )
    return {"status": "learned", "skill": {
        "name": skill["name"],
        "trigger": skill["trigger"],
        "category": skill["category"],
        "tools": skill["tools"],
    }}


@router.post("/api/skills/import")
async def import_skills(_: bool = Depends(_api.verify_api_key)):
    """Re-import all .md skill files from definitions/ into the DB."""
    count = _api._skills_manager._db.import_from_files()
    _api._skills_manager._db.load_all_to_cache()
    _api._skills_manager.skills = _api._skills_manager._db.list_all()
    return {"status": "imported", "count": count}
