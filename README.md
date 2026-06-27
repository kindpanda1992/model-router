# Model Router

多上游 AI 模型智能路由网关，一套 API 聚合 gpt4free + 5 个 Free-API，自动故障切换。

## 架构

```
客户端 → Model Router :8888 → g4f (787 models)
                             → DeepSeek Free
                             → Qwen Free
                             → GLM Free
                             → Kimi Free
                             → Doubao Free
```

## 快速启动

```bash
docker compose up -d
```

## 使用

| 模型名 | 效果 |
|--------|------|
| `auto` | gpt4free 自动路由，无需 token |
| `deepseek_auto` | DeepSeek 自动路由 |
| `g4f:gpt-4o-mini` | 指定某个模型 |

API 地址：`http://localhost:8888/v1`

Web UI：`http://localhost:8888`

## 路由规则

1. 按优先级依次尝试模型
2. 连续失败 3 次自动跳过
3. 每 5 分钟重置失败计数
4. 每 24 小时自动刷新模型列表

## 项目结构

```
├── docker-compose.yml
├── Dockerfile
├── app/
│   ├── main.py          # FastAPI + Web UI
│   ├── router.py        # 路由引擎
│   ├── db.py            # SQLite 数据层
│   └── scheduler.py     # 定时任务
└── g4f-fix/             # gpt4free 容器修复脚本
```
