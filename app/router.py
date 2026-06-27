import httpx
from app.db import (
    get_backend, get_backends, get_enabled_models,
    get_config, record_fail, record_success, add_log, reset_fail_counts,
)


def chat_url(base_url: str) -> str:
    """智能拼接 chat completions URL：如果 base_url 以 /v1 结尾则直接加 /chat/completions"""
    return f"{base_url.rstrip('/')}/chat/completions" if base_url.rstrip("/").endswith("/v1") else f"{base_url}/v1/chat/completions"


def parse_model(model_name: str) -> tuple[str, str]:
    """
    解析模型名。支持两种格式：
    - "backend_id:model_id" 如 "g4f:gpt-4o-mini"、"deepseek:deepseek_auto"
    - "model_id" 无前缀，使用默认 backend
    返回 (backend_id, model_id)
    """
    if ":" in model_name:
        parts = model_name.split(":", 1)
        return parts[0], parts[1]
    return "", model_name


async def resolve_backend(bid_hint: str) -> dict | None:
    """解析 backend，先按 id 查找，再按 auto_model_name 查找"""
    if bid_hint:
        backend = await get_backend(bid_hint)
        if backend and backend["enabled"]:
            return backend
        # 也可能传入的是 auto_model_name
        backends = await get_backends()
        for b in backends:
            if b["enabled"] and b["auto_model_name"] == bid_hint:
                return b
    # fallback to default backend
    default = await get_config("default_backend") or "g4f"
    backend = await get_backend(default)
    if backend and backend["enabled"]:
        return backend
    # last resort: first enabled backend
    backends = await get_backends()
    for b in backends:
        if b["enabled"]:
            return b
    return None


async def route_request(request_body: dict, forward_headers: dict = None) -> dict:
    """
    核心路由：解析 backend + 模型，支持 backend:model 前缀。
    如果 model 匹配 backend 的 auto_model_name，则在该 backend 内自动切换。
    """
    threshold = int(await get_config("failure_threshold") or "3")
    original_model = request_body.get("model", "")
    fwd_headers = {"Content-Type": "application/json"}
    if forward_headers:
        for k, v in forward_headers.items():
            if k.lower() in ("authorization", "x-api-key", "api-key", "x-token"):
                fwd_headers[k] = v

    # 解析 backend 和 model
    parsed_bid, parsed_model = parse_model(original_model)

    # 解析 backend
    backend = await resolve_backend(parsed_bid if parsed_bid else original_model)
    if not backend:
        return {"error": "没有可用的 Backend", "status_code": 503, "backend_used": None, "model_used": None}

    bid = backend["id"]
    base_url = backend["base_url"]
    auto_name = backend["auto_model_name"]

    # 确定实际要使用的 model
    actual_model = parsed_model if parsed_bid else original_model

    # 如果不是 auto 模型，直接透传到对应 backend
    if actual_model != auto_name:
        modified_body = {**request_body, "model": actual_model}
        try:
            async with httpx.AsyncClient(timeout=120) as client:
                resp = await client.post(
                    chat_url(base_url),
                    json=modified_body,
                    headers=fwd_headers,
                )
            if resp.status_code == 200:
                await record_success(bid, actual_model)
                return {"response": resp.json(), "status_code": 200, "backend_used": bid, "model_used": actual_model}
            else:
                await record_fail(bid, actual_model)
                err = {}
                try:
                    err = resp.json()
                except Exception:
                    err = {"error": resp.text[:200]}
                return {"error": err, "status_code": resp.status_code, "backend_used": bid, "model_used": actual_model}
        except Exception as e:
            await record_fail(bid, actual_model)
            return {"error": {"error": str(e)[:200]}, "status_code": 502, "backend_used": bid, "model_used": actual_model}

    # auto 模式：在该 backend 内按优先级尝试
    models = await get_enabled_models(bid)

    # free-api 系列通常只有一个模型，直接用它
    if not models:
        if bid in ("deepseek", "qwen", "glm", "kimi", "doubao"):
            models = [{"id": f"{bid}-chat", "priority": 0, "fail_count": 0, "enabled": True}]
        else:
            return {"error": f"Backend {bid} 没有可用模型", "status_code": 503, "backend_used": bid, "model_used": None}

    tried = []
    last_error = None

    for m in models:
        mid = m["id"]
        if m["fail_count"] >= threshold:
            tried.append(f"{mid}(skipped)")
            continue

        modified_body = {**request_body, "model": mid}
        try:
            async with httpx.AsyncClient(timeout=120) as client:
                resp = await client.post(
                    chat_url(base_url),
                    json=modified_body,
                    headers=fwd_headers,
                )
            if resp.status_code == 200:
                await record_success(bid, mid)
                if original_model != mid:
                    await add_log(bid, original_model, mid, "auto switch")
                return {
                    "response": resp.json(),
                    "status_code": 200,
                    "backend_used": bid,
                    "model_used": mid,
                }
            else:
                await record_fail(bid, mid)
                err_body = {}
                try:
                    err_body = resp.json()
                except Exception:
                    err_body = {"error": resp.text[:200]}
                last_error = err_body
                tried.append(f"{mid}({resp.status_code})")
                await add_log(bid, original_model, mid, f"HTTP {resp.status_code}")
        except Exception as e:
            await record_fail(bid, mid)
            last_error = {"error": str(e)[:200]}
            tried.append(f"{mid}(exception)")
            await add_log(bid, original_model, mid, f"Exception: {str(e)[:100]}")

    return {
        "error": {
            "message": f"Backend {bid} 所有模型不可用，尝试 {len(tried)} 个",
            "tried": tried,
            "last_error": last_error,
        },
        "status_code": 503,
        "backend_used": bid,
        "model_used": None,
    }


async def periodic_recovery():
    await reset_fail_counts()
    await add_log("system", "system", "system", "定时恢复：所有模型 fail_count 已重置")
