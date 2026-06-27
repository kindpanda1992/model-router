import os
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, Query
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
import httpx

from app.db import (
    init_db, get_all_models, get_enabled_models,
    update_priority, toggle_model, get_config, set_config, get_logs,
    get_backends, get_backend, upsert_backend, delete_backend, toggle_backend,
    record_success, record_fail,
)
from app.router import route_request, periodic_recovery, chat_url
from app.scheduler import start_scheduler


@asynccontextmanager
async def lifespan(app: FastAPI):
    os.makedirs("/data", exist_ok=True)
    await init_db()
    start_scheduler()
    from apscheduler.schedulers.asyncio import AsyncIOScheduler
    sched = AsyncIOScheduler()
    sched.add_job(periodic_recovery, "interval", minutes=5, id="recovery")
    sched.start()
    yield


app = FastAPI(title="Model Router", lifespan=lifespan)


# ===== OpenAI 兼容端点 =====

@app.post("/v1/chat/completions")
async def chat_completions(request: Request):
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body"}, status_code=400)

    is_stream = body.get("stream", False)
    if is_stream:
        return await stream_chat(request, body)

    result = await route_request(body, forward_headers=dict(request.headers))
    if result.get("error"):
        return JSONResponse(result["error"], status_code=result["status_code"])
    return result["response"]


async def stream_chat(request: Request, body: dict):
    from app.router import parse_model, resolve_backend
    parsed_bid, parsed_model = parse_model(body.get("model", ""))
    backend = await resolve_backend(parsed_bid if parsed_bid else body.get("model", ""))
    if not backend:
        return JSONResponse({"error": "No backend available"}, status_code=503)

    bid = backend["id"]
    base_url = backend["base_url"]
    auto_name = backend["auto_model_name"]
    actual_model = parsed_model if parsed_bid else body.get("model", "")

    if actual_model == auto_name:
        models = await get_enabled_models(bid)
        threshold = int(await get_config("failure_threshold") or "3")
        found = None
        if not models and bid in ("deepseek", "qwen", "glm", "kimi", "doubao"):
            found = f"{bid}-chat"
        else:
            for m in models:
                if m["fail_count"] < threshold:
                    found = m["id"]
                    break
        if not found:
            return JSONResponse({"error": "No available model"}, status_code=503)
        actual_model = found

    modified_body = {**body, "model": actual_model, "stream": True}

    async def event_stream():
        try:
            fwd_headers = {"Content-Type": "application/json"}
            for k, v in request.headers.items():
                if k.lower() in ("authorization", "x-api-key", "api-key", "x-token"):
                    fwd_headers[k] = v
            async with httpx.AsyncClient(timeout=300) as client:
                async with client.stream(
                    "POST", chat_url(base_url),
                    json=modified_body,
                    headers=fwd_headers,
                ) as resp:
                    async for chunk in resp.aiter_bytes():
                        yield chunk
            await record_success(bid, actual_model)
        except Exception:
            await record_fail(bid, actual_model)
            yield b'data: {"error": "stream failed"}\n\n'

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@app.get("/v1/models")
async def list_models():
    backends = await get_backends()
    data = []
    for b in backends:
        if not b["enabled"]:
            continue
        data.append({"id": b["auto_model_name"], "object": "model", "owned_by": f"router:{b['id']}"})
        models = await get_enabled_models(b["id"])
        for m in models:
            data.append({"id": m["id"], "object": "model", "owned_by": f"router:{b['id']}"})
    return {"object": "list", "data": data}


# ===== Web UI =====

WEB_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Model Router - 控制台</title>
<style>
*{margin:0;padding:0;box-sizing:border-box}
body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;background:#0f1117;color:#e1e4e8;min-height:100vh}
.header{background:#161b22;border-bottom:1px solid #30363d;padding:14px 24px;display:flex;align-items:center;justify-content:space-between}
.header h1{font-size:18px;color:#58a6ff}
.header span{font-size:12px;color:#8b949e}
.container{max-width:1500px;margin:0 auto;padding:20px}
.tabs{display:flex;gap:6px;margin-bottom:20px;flex-wrap:wrap}
.tab{padding:7px 16px;border-radius:6px;cursor:pointer;font-size:13px;border:1px solid #30363d;background:transparent;color:#c9d1d9}
.tab.active{background:#1f6feb;border-color:#1f6feb;color:#fff}
.tab:hover:not(.active){background:#21262d}
.panel{display:none}
.panel.active{display:block}
.card{background:#161b22;border:1px solid #30363d;border-radius:8px;padding:18px;margin-bottom:16px}
.card h3{font-size:14px;margin-bottom:10px;color:#58a6ff}
table{width:100%;border-collapse:collapse;font-size:12px}
th,td{padding:8px 10px;text-align:left;border-bottom:1px solid #21262d}
th{color:#8b949e;font-weight:600;font-size:11px;text-transform:uppercase}
tr:hover{background:#1c2128}
.badge{padding:2px 8px;border-radius:10px;font-size:10px;font-weight:600}
.badge-ok{background:#1a3a1a;color:#3fb950}
.badge-fail{background:#3a1a1a;color:#f85149}
.badge-warn{background:#3a351a;color:#d2991d}
.badge-skip{background:#3a2a3a;color:#bc8cff}
.badge-info{background:#1a2a3a;color:#58a6ff}
button.btn{padding:5px 12px;border-radius:5px;font-size:12px;cursor:pointer;border:1px solid #30363d;background:#21262d;color:#c9d1d9}
button.btn:hover{background:#30363d}
button.btn-primary{background:#238636;border-color:#238636;color:#fff}
button.btn-primary:hover{background:#2ea043}
button.btn-danger{background:#da3633;border-color:#da3633;color:#fff}
button.btn-sm{padding:3px 8px;font-size:10px}
input,select{padding:6px 10px;border-radius:5px;border:1px solid #30363d;background:#0d1117;color:#c9d1d9;font-size:12px}
.row{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:10px}
.row label{font-size:12px;color:#8b949e;min-width:100px}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:12px;margin-bottom:20px}
.stat-card{background:#161b22;border:1px solid #30363d;border-radius:8px;padding:16px;text-align:center}
.stat-value{font-size:28px;font-weight:700;color:#58a6ff}
.stat-label{font-size:11px;color:#8b949e;margin-top:2px}
.model-id{font-family:monospace;font-size:11px;color:#58a6ff}
.backend-name{font-family:monospace;font-size:11px;color:#d2991d}
.toast{position:fixed;bottom:24px;right:24px;padding:10px 18px;border-radius:8px;font-size:12px;z-index:999;animation:fadeIn .3s}
.toast-ok{background:#1a3a1a;color:#3fb950;border:1px solid #3fb950}
.toast-err{background:#3a1a1a;color:#f85149;border:1px solid #f85149}
@keyframes fadeIn{from{opacity:0;transform:translateY(10px)}to{opacity:1;transform:translateY(0)}}
.log-line{font-size:11px;padding:5px 0;border-bottom:1px solid #21262d;font-family:monospace}
.log-time{color:#8b949e}
.log-reason{color:#d2991d}
.backend-card{display:flex;align-items:center;justify-content:space-between;padding:12px 16px;background:#161b22;border:1px solid #30363d;border-radius:8px;margin-bottom:8px}
.backend-card .info{flex:1}
.backend-card .name{font-size:14px;color:#58a6ff;margin-bottom:2px}
.backend-card .detail{font-size:11px;color:#8b949e}
pre.code{font-size:12px;background:#0d1117;border-radius:6px;padding:14px;overflow-x:auto;line-height:1.7;color:#c9d1d9;border:1px solid #30363d}
pre.code strong{color:#58a6ff}
.filter-bar{margin-bottom:12px;display:flex;gap:8px;align-items:center}
.filter-bar select{padding:5px 10px;width:auto}
</style>
</head>
<body>
<div class="header">
<h1>Model Router</h1>
<span id="status-dot">● 运行中</span>
</div>
<div class="container">
<div class="stats" id="stats"></div>
<div class="tabs">
<button class="tab active" onclick="switchTab('backends')">上游源</button>
<button class="tab" onclick="switchTab('models')">模型列表</button>
<button class="tab" onclick="switchTab('config')">配置</button>
<button class="tab" onclick="switchTab('logs')">切换日志</button>
</div>

<!-- Backends Panel -->
<div class="panel active" id="panel-backends">
<div class="card">
<h3>上游源管理</h3>
<div id="backend-list"></div>
<div class="row" style="margin-top:16px;padding-top:12px;border-top:1px solid #21262d">
<input type="text" id="new-bid" placeholder="ID (如 g4f)" style="width:120px">
<input type="text" id="new-bname" placeholder="名称" style="width:140px">
<input type="text" id="new-burl" placeholder="Base URL" style="width:260px">
<input type="text" id="new-bauto" placeholder="Auto名称(如 auto)" style="width:140px">
<button class="btn btn-primary" onclick="addBackend()">添加上游源</button>
</div>
</div>
<div class="card">
<h3>API 使用说明</h3>
<pre class="code">
所有 upstream 共用同一端口 <strong>8888</strong>，通过模型名前缀区分：

<strong>格式：backend_id:model_name</strong>

# 使用 gpt4free 自动路由（模型填 auto）
curl http://localhost:8888/v1/chat/completions \\
  -H "Content-Type: application/json" \\
  -d '{"model":"<strong>auto</strong>","messages":[{"role":"user","content":"hello"}]}'

# 使用 DeepSeek 自动路由
curl http://localhost:8888/v1/chat/completions \\
  -H "Content-Type: application/json" \\
  -d '{"model":"<strong>deepseek_auto</strong>","messages":[{"role":"user","content":"hello"}]}'

# 直接指定某个 backend 的具体模型
curl http://localhost:8888/v1/chat/completions \\
  -H "Content-Type: application/json" \\
  -d '{"model":"<strong>g4f:gpt-4o-mini</strong>","messages":[{"role":"user","content":"hello"}]}'

# 路由规则
1. 模型名含 ":" → 冒号前为 backend_id，冒号后为 model
2. 模型名无 ":" → 自动匹配 backend 的 auto_model_name
3. 都匹配不上 → 使用默认 backend（g4f）
4. model 匹配 auto_model_name → 在对应 backend 内按优先级依次尝试
5. 每 24 小时自动从各 upstream 刷新模型列表
6. 每 5 分钟自动重置失败计数
</pre>
</div>
</div>

<!-- Models Panel -->
<div class="panel" id="panel-models">
<div class="card">
<h3>模型列表</h3>
<div class="filter-bar">
<select id="model-filter" onchange="loadModels()">
<option value="">全部上游源</option>
</select>
<button class="btn btn-primary btn-sm" onclick="refreshAll()">刷新列表</button>
<button class="btn btn-sm" onclick="recoverAll()">重置失败计数</button>
</div>
<table><thead><tr>
<th>上游源</th><th>优先级</th><th>模型 ID</th><th>状态</th><th>失败次数</th><th>成功/失败</th><th>最后成功</th><th>最后失败</th><th>操作</th>
</tr></thead><tbody id="model-table"></tbody></table>
</div>
</div>

<!-- Config Panel -->
<div class="panel" id="panel-config">
<div class="card">
<h3>全局配置</h3>
<div class="row">
<label>失败切换阈值</label>
<input type="number" id="cfg-threshold" min="1" max="20" style="width:100px">
<span style="font-size:11px;color:#8b949e">连续失败 N 次后跳过该模型</span>
</div>
<div class="row">
<label>恢复间隔(分钟)</label>
<input type="number" id="cfg-recovery" min="1" max="1440" style="width:100px">
<span style="font-size:11px;color:#8b949e">定时重置失败计数</span>
</div>
<div class="row">
<label>默认上游源</label>
<input type="text" id="cfg-default-backend" style="width:150px">
<span style="font-size:11px;color:#8b949e">模型名无前缀时的默认 backend</span>
</div>
<button class="btn btn-primary" onclick="saveConfig()">保存配置</button>
</div>
</div>

<!-- Logs Panel -->
<div class="panel" id="panel-logs">
<div class="card">
<h3>最近切换记录</h3>
<div id="log-list" style="max-height:600px;overflow-y:auto"></div>
</div>
</div>
</div>
<div id="toast"></div>
<script>
let state = {backends:[], models:[], config:{}};

async function api(path, opts={}) {
    const res = await fetch('/api' + path, {headers:{'Content-Type':'application/json'}, ...opts});
    return res.json();
}

function toast(msg, isErr=false) {
    const t = document.getElementById('toast');
    t.textContent = msg; t.className = 'toast ' + (isErr?'toast-err':'toast-ok');
    setTimeout(() => t.className = '', 2500);
}

function switchTab(name) {
    const idx = {backends:1, models:2, config:3, logs:4};
    document.querySelectorAll('.tab').forEach(b => b.classList.remove('active'));
    document.querySelectorAll('.panel').forEach(p => p.classList.remove('active'));
    document.querySelector(`.tab:nth-child(${idx[name]})`).classList.add('active');
    document.getElementById('panel-' + name).classList.add('active');
    if (name === 'backends') loadBackends();
    if (name === 'models') loadModels();
    if (name === 'config') loadConfig();
    if (name === 'logs') loadLogs();
}

async function loadStats() {
    const m = await api('/models');
    const backends = await api('/backends');
    const total = m.length;
    const ok = m.filter(x => x.fail_count < 3 && x.enabled).length;
    const fail = m.filter(x => x.fail_count >= 3).length;
    const disabled = m.filter(x => !x.enabled).length;
    document.getElementById('stats').innerHTML = `
        <div class="stat-card"><div class="stat-value">${backends.length}</div><div class="stat-label">上游源</div></div>
        <div class="stat-card"><div class="stat-value">${total}</div><div class="stat-label">模型总数</div></div>
        <div class="stat-card"><div class="stat-value" style="color:#3fb950">${ok}</div><div class="stat-label">可用模型</div></div>
        <div class="stat-card"><div class="stat-value" style="color:#f85149">${fail}</div><div class="stat-label">超阈值</div></div>
        <div class="stat-card"><div class="stat-value" style="color:#8b949e">${disabled}</div><div class="stat-label">已禁用</div></div>`;
}

async function loadBackends() {
    const backends = await api('/backends');
    document.getElementById('backend-list').innerHTML = backends.map(b => `
        <div class="backend-card">
        <div class="info">
            <div class="name">${b.name} <span class="badge badge-info">${b.id}</span> ${b.enabled?'':'<span class="badge badge-skip">已禁用</span>'}</div>
            <div class="detail">URL: ${b.base_url} &nbsp;|&nbsp; Auto: <strong>${b.auto_model_name}</strong></div>
        </div>
        <div style="display:flex;gap:6px">
            <button class="btn btn-sm" onclick="refreshBackend('${b.id}')">刷新</button>
            <button class="btn btn-sm ${b.enabled?'btn-danger':'btn-primary'}" onclick="toggleBackend('${b.id}',${!b.enabled})">${b.enabled?'禁用':'启用'}</button>
            <button class="btn btn-sm btn-danger" onclick="delBackend('${b.id}')">删除</button>
        </div>
        </div>`).join('');
    loadStats();
}

async function addBackend() {
    const d = {
        id: document.getElementById('new-bid').value.trim(),
        name: document.getElementById('new-bname').value.trim(),
        base_url: document.getElementById('new-burl').value.trim(),
        auto_model_name: document.getElementById('new-bauto').value.trim() || 'auto',
    };
    if (!d.id || !d.base_url) { toast('ID 和 URL 必填', true); return; }
    await api('/backends', {method:'PUT', body:JSON.stringify(d)});
    document.getElementById('new-bid').value = '';
    document.getElementById('new-bname').value = '';
    document.getElementById('new-burl').value = '';
    document.getElementById('new-bauto').value = '';
    loadBackends();
    toast('上游源已添加');
}

async function refreshBackend(id) {
    await api('/backends/' + id + '/refresh', {method:'POST'});
    toast('刷新已触发');
    setTimeout(loadModels, 2000);
}

async function toggleBackend(id, enable) {
    await api('/backends/' + id + '/toggle', {method:'PUT', body:JSON.stringify({enabled:enable})});
    loadBackends();
}

async function delBackend(id) {
    if (!confirm('删除上游源 ' + id + '？将同时删除其所有模型数据。')) return;
    await api('/backends/' + id, {method:'DELETE'});
    loadBackends();
    loadStats();
}

async function loadModels() {
    const filter = document.getElementById('model-filter')?.value || '';
    const d = filter ? await api('/models?backend_id=' + filter) : await api('/models');
    const backends = await api('/backends');
    // Update filter dropdown
    const sel = document.getElementById('model-filter');
    if (sel) { sel.innerHTML = '<option value="">全部上游源</option>' + backends.map(b => `<option value="${b.id}" ${filter===b.id?'selected':''}>${b.name} (${b.id})</option>`).join(''); }
    loadStats();
    const tbody = document.getElementById('model-table');
    function bclass(fc, en) { if (!en) return 'badge-skip'; if (fc >= 3) return 'badge-fail'; if (fc > 0) return 'badge-warn'; return 'badge-ok'; }
    function btext(fc, en) { if (!en) return '已禁用'; if (fc >= 3) return '跳过'; if (fc > 0) return '异常'; return '正常'; }
    tbody.innerHTML = d.map(m => `
        <tr>
            <td><span class="backend-name">${m.backend_id}</span></td>
            <td><input type="number" value="${m.priority}" style="width:55px;padding:3px 6px" onchange="updatePriority('${m.backend_id}','${m.id}',this.value)"></td>
            <td><span class="model-id">${m.id}</span></td>
            <td><span class="badge ${bclass(m.fail_count,m.enabled)}">${btext(m.fail_count,m.enabled)}</span></td>
            <td>${m.fail_count}</td>
            <td><span style="color:#3fb950">${m.total_success}</span>/<span style="color:#f85149">${m.total_fail}</span></td>
            <td style="font-size:10px;color:#8b949e">${m.last_success?m.last_success.slice(0,19):'-'}</td>
            <td style="font-size:10px;color:#8b949e">${m.last_fail?m.last_fail.slice(0,19):'-'}</td>
            <td><button class="btn btn-sm ${m.enabled?'btn-danger':'btn-primary'}" onclick="toggleModel('${m.backend_id}','${m.id}',${!m.enabled})">${m.enabled?'禁用':'启用'}</button></td>
        </tr>`).join('');
}

async function updatePriority(bid, mid, val) {
    await api('/models/' + bid + '/' + encodeURIComponent(mid) + '/priority', {method:'PUT', body:JSON.stringify({priority:parseInt(val)})});
    loadStats();
}

async function toggleModel(bid, mid, enable) {
    await api('/models/' + bid + '/' + encodeURIComponent(mid) + '/toggle', {method:'PUT', body:JSON.stringify({enabled:enable})});
    loadModels();
    toast(`模型已${enable?'启用':'禁用'}`);
}

async function refreshAll() { await api('/refresh', {method:'POST'}); toast('刷新已触发'); setTimeout(loadModels,2000); }
async function recoverAll() { await api('/recover', {method:'POST'}); toast('失败计数已重置'); loadModels(); }

async function loadConfig() {
    state.config = await api('/config');
    document.getElementById('cfg-threshold').value = state.config.failure_threshold;
    document.getElementById('cfg-recovery').value = state.config.recovery_minutes;
    document.getElementById('cfg-default-backend').value = state.config.default_backend;
}

async function saveConfig() {
    await api('/config', {method:'PUT', body:JSON.stringify({
        failure_threshold: document.getElementById('cfg-threshold').value,
        recovery_minutes: document.getElementById('cfg-recovery').value,
        default_backend: document.getElementById('cfg-default-backend').value,
    })});
    toast('配置已保存');
}

async function loadLogs() {
    const d = await api('/logs?limit=200');
    document.getElementById('log-list').innerHTML = d.map(l => `
        <div class="log-line">
            <span class="log-time">${l.timestamp?l.timestamp.slice(0,19):''}</span>
            <span class="backend-name">[${l.backend_id}]</span>
            <span class="model-id">${l.model_from}</span> → <span class="model-id">${l.model_to}</span>
            <span class="log-reason">${l.reason}</span>
        </div>`).join('');
}

loadBackends(); loadStats();
</script>
</body>
</html>"""


@app.get("/", response_class=HTMLResponse)
async def webui():
    return WEB_HTML


# ===== Backend API =====

@app.get("/api/backends")
async def api_backends():
    return await get_backends()


@app.put("/api/backends")
async def api_add_backend(request: Request):
    body = await request.json()
    await upsert_backend(body["id"], body["name"], body["base_url"], body.get("auto_model_name", "auto"))
    return {"ok": True}


@app.delete("/api/backends/{backend_id}")
async def api_del_backend(backend_id: str):
    await delete_backend(backend_id)
    return {"ok": True}


@app.put("/api/backends/{backend_id}/toggle")
async def api_toggle_backend(backend_id: str, request: Request):
    body = await request.json()
    await toggle_backend(backend_id, body["enabled"])
    return {"ok": True}


@app.post("/api/backends/{backend_id}/refresh")
async def api_refresh_backend(backend_id: str):
    from app.scheduler import fetch_models_for_backend
    import asyncio
    backend = await get_backend(backend_id)
    if backend:
        asyncio.create_task(fetch_models_for_backend(backend))
    return {"ok": True}


# ===== Model API =====

@app.get("/api/models")
async def api_models(backend_id: str = None):
    return await get_all_models(backend_id)


@app.put("/api/models/{backend_id}/{model_id}/priority")
async def api_update_priority(backend_id: str, model_id: str, request: Request):
    body = await request.json()
    await update_priority(backend_id, model_id, body["priority"])
    return {"ok": True}


@app.put("/api/models/{backend_id}/{model_id}/toggle")
async def api_toggle_model(backend_id: str, model_id: str, request: Request):
    body = await request.json()
    await toggle_model(backend_id, model_id, body["enabled"])
    return {"ok": True}


# ===== Config API =====

@app.get("/api/config")
async def api_get_config():
    return {
        "failure_threshold": await get_config("failure_threshold"),
        "recovery_minutes": await get_config("recovery_minutes"),
        "default_backend": await get_config("default_backend"),
    }


@app.put("/api/config")
async def api_set_config(request: Request):
    body = await request.json()
    for key in ["failure_threshold", "recovery_minutes", "default_backend"]:
        if key in body:
            await set_config(key, str(body[key]))
    return {"ok": True}


# ===== Logs API =====

@app.get("/api/logs")
async def api_logs(limit: int = 100):
    return await get_logs(limit)


# ===== Action API =====

@app.post("/api/refresh")
async def api_refresh():
    from app.scheduler import fetch_all_models
    import asyncio
    asyncio.create_task(fetch_all_models())
    return {"ok": True}


@app.post("/api/recover")
async def api_recover():
    await periodic_recovery()
    return {"ok": True}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8888)
