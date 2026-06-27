import httpx
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from app.db import get_backends, upsert_models, add_log

scheduler = AsyncIOScheduler()


async def fetch_models_for_backend(backend: dict):
    """从单个 backend 拉取模型列表"""
    base_url = backend["base_url"]
    backend_id = backend["id"]
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            # Smart URL: if base_url ends with /v1, use /models; else use /v1/models
            url = f"{base_url}/models" if base_url.rstrip("/").endswith("/v1") else f"{base_url}/v1/models"
            resp = await client.get(url)
            resp.raise_for_status()
            data = resp.json()
            models = data.get("data", [])

            # free-api 系列可能只返回一个模型
            if not models and backend_id in ("deepseek", "qwen", "glm", "kimi", "doubao"):
                models = [{"id": f"{backend_id}-chat", "owned_by": backend_id}]

            await upsert_models(backend_id, models)
            await add_log(backend_id, "system", "system", f"已更新 {len(models)} 个模型")
            print(f"[Scheduler] {backend_id}: updated {len(models)} models")
    except Exception as e:
        print(f"[Scheduler] {backend_id}: failed - {e}")
        await add_log(backend_id, "system", "system", f"更新失败: {str(e)[:100]}")


async def fetch_all_models():
    backends = await get_backends()
    for b in backends:
        if b["enabled"]:
            await fetch_models_for_backend(b)


def start_scheduler():
    scheduler.add_job(fetch_all_models, "interval", hours=24, id="fetch_models")
    scheduler.add_job(fetch_all_models, "date")
    scheduler.start()
    print("[Scheduler] Started")
