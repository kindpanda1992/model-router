import aiosqlite
import json
from datetime import datetime

DB_PATH = "/data/router.db"


async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS backends (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                base_url TEXT NOT NULL,
                auto_model_name TEXT DEFAULT 'auto',
                enabled BOOLEAN DEFAULT 1
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS models (
                id TEXT NOT NULL,
                backend_id TEXT NOT NULL,
                provider TEXT DEFAULT '',
                priority INTEGER DEFAULT 999,
                enabled BOOLEAN DEFAULT 1,
                fail_count INTEGER DEFAULT 0,
                last_fail TEXT,
                last_success TEXT,
                total_success INTEGER DEFAULT 0,
                total_fail INTEGER DEFAULT 0,
                PRIMARY KEY (backend_id, id)
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT,
                backend_id TEXT,
                model_from TEXT,
                model_to TEXT,
                reason TEXT
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS config (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        """)
        await db.execute("INSERT OR IGNORE INTO config (key, value) VALUES ('failure_threshold', '3')")
        await db.execute("INSERT OR IGNORE INTO config (key, value) VALUES ('recovery_minutes', '5')")
        await db.execute("INSERT OR IGNORE INTO config (key, value) VALUES ('default_backend', 'g4f')")
        await db.execute(
            "INSERT OR IGNORE INTO backends (id, name, base_url, auto_model_name) VALUES ('g4f', 'GPT4Free', 'http://g4f:8080/v1', 'auto')"
        )
        await db.execute(
            "INSERT OR IGNORE INTO backends (id, name, base_url, auto_model_name) VALUES ('deepseek', 'DeepSeek Free', 'http://free-deepseek:8000', 'deepseek_auto')"
        )
        await db.execute(
            "INSERT OR IGNORE INTO backends (id, name, base_url, auto_model_name) VALUES ('qwen', 'Qwen Free', 'http://free-qwen:8000', 'qwen_auto')"
        )
        await db.execute(
            "INSERT OR IGNORE INTO backends (id, name, base_url, auto_model_name) VALUES ('glm', 'GLM Free', 'http://free-glm:8000', 'glm_auto')"
        )
        await db.execute(
            "INSERT OR IGNORE INTO backends (id, name, base_url, auto_model_name) VALUES ('kimi', 'Kimi Free', 'http://free-kimi:8000', 'kimi_auto')"
        )
        await db.execute(
            "INSERT OR IGNORE INTO backends (id, name, base_url, auto_model_name) VALUES ('doubao', 'Doubao Free', 'http://free-doubao:8000', 'doubao_auto')"
        )
        await db.commit()


async def get_config(key: str) -> str:
    async with aiosqlite.connect(DB_PATH) as db:
        row = await db.execute_fetchall("SELECT value FROM config WHERE key = ?", (key,))
        return row[0][0] if row else ""


async def set_config(key: str, value: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("INSERT OR REPLACE INTO config (key, value) VALUES (?, ?)", (key, value))
        await db.commit()


async def get_backends():
    async with aiosqlite.connect(DB_PATH) as db:
        rows = await db.execute_fetchall(
            "SELECT id, name, base_url, auto_model_name, enabled FROM backends ORDER BY id"
        )
        return [{"id": r[0], "name": r[1], "base_url": r[2], "auto_model_name": r[3], "enabled": bool(r[4])} for r in rows]


async def get_backend(backend_id: str) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        row = await db.execute_fetchall(
            "SELECT id, name, base_url, auto_model_name, enabled FROM backends WHERE id = ?", (backend_id,)
        )
        if not row:
            return None
        return {"id": row[0][0], "name": row[0][1], "base_url": row[0][2], "auto_model_name": row[0][3], "enabled": bool(row[0][4])}


async def upsert_backend(backend_id: str, name: str, base_url: str, auto_model_name: str = "auto"):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR REPLACE INTO backends (id, name, base_url, auto_model_name) VALUES (?, ?, ?, ?)",
            (backend_id, name, base_url, auto_model_name),
        )
        await db.commit()


async def delete_backend(backend_id: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM backends WHERE id = ?", (backend_id,))
        await db.execute("DELETE FROM models WHERE backend_id = ?", (backend_id,))
        await db.commit()


async def toggle_backend(backend_id: str, enabled: bool):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE backends SET enabled = ? WHERE id = ?", (int(enabled), backend_id))
        await db.commit()


async def upsert_models(backend_id: str, models_data: list):
    async with aiosqlite.connect(DB_PATH) as db:
        for m in models_data:
            mid = m["id"]
            await db.execute(
                """INSERT INTO models (id, backend_id, provider)
                   VALUES (?, ?, ?)
                   ON CONFLICT(backend_id, id) DO UPDATE SET provider=excluded.provider""",
                (mid, backend_id, m.get("owned_by", "")),
            )
        await db.commit()


async def get_enabled_models(backend_id: str):
    async with aiosqlite.connect(DB_PATH) as db:
        rows = await db.execute_fetchall(
            "SELECT id, priority, fail_count, enabled FROM models WHERE backend_id=? AND enabled=1 ORDER BY priority ASC, id ASC",
            (backend_id,),
        )
        return [{"id": r[0], "priority": r[1], "fail_count": r[2], "enabled": bool(r[3])} for r in rows]


async def get_all_models(backend_id: str = None):
    async with aiosqlite.connect(DB_PATH) as db:
        if backend_id:
            rows = await db.execute_fetchall(
                "SELECT id, backend_id, provider, priority, enabled, fail_count, last_fail, last_success, total_success, total_fail FROM models WHERE backend_id=? ORDER BY priority ASC, id ASC",
                (backend_id,),
            )
        else:
            rows = await db.execute_fetchall(
                "SELECT id, backend_id, provider, priority, enabled, fail_count, last_fail, last_success, total_success, total_fail FROM models ORDER BY backend_id, priority ASC, id ASC"
            )
        return [
            {
                "id": r[0], "backend_id": r[1], "provider": r[2],
                "priority": r[3], "enabled": bool(r[4]), "fail_count": r[5],
                "last_fail": r[6], "last_success": r[7],
                "total_success": r[8], "total_fail": r[9],
            }
            for r in rows
        ]


async def record_fail(backend_id: str, model_id: str):
    now = datetime.now().isoformat()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE models SET fail_count = fail_count + 1, last_fail = ?, total_fail = total_fail + 1 WHERE backend_id=? AND id=?",
            (now, backend_id, model_id),
        )
        await db.commit()


async def record_success(backend_id: str, model_id: str):
    now = datetime.now().isoformat()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE models SET fail_count = 0, last_success = ?, total_success = total_success + 1 WHERE backend_id=? AND id=?",
            (now, backend_id, model_id),
        )
        await db.commit()


async def reset_fail_counts(backend_id: str = None):
    async with aiosqlite.connect(DB_PATH) as db:
        if backend_id:
            await db.execute("UPDATE models SET fail_count = 0 WHERE backend_id=?", (backend_id,))
        else:
            await db.execute("UPDATE models SET fail_count = 0")
        await db.commit()


async def update_priority(backend_id: str, model_id: str, priority: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE models SET priority = ? WHERE backend_id=? AND id=?", (priority, backend_id, model_id))
        await db.commit()


async def toggle_model(backend_id: str, model_id: str, enabled: bool):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE models SET enabled = ? WHERE backend_id=? AND id=?", (int(enabled), backend_id, model_id))
        await db.commit()


async def add_log(backend_id: str, model_from: str, model_to: str, reason: str):
    now = datetime.now().isoformat()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO logs (timestamp, backend_id, model_from, model_to, reason) VALUES (?, ?, ?, ?, ?)",
            (now, backend_id, model_from, model_to, reason),
        )
        await db.execute("DELETE FROM logs WHERE id NOT IN (SELECT id FROM logs ORDER BY id DESC LIMIT 500)")
        await db.commit()


async def get_logs(limit: int = 100):
    async with aiosqlite.connect(DB_PATH) as db:
        rows = await db.execute_fetchall(
            "SELECT timestamp, backend_id, model_from, model_to, reason FROM logs ORDER BY id DESC LIMIT ?",
            (limit,),
        )
        return [{"timestamp": r[0], "backend_id": r[1], "model_from": r[2], "model_to": r[3], "reason": r[4]} for r in rows]
