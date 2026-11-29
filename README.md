# 电梯井道导轨垫片备料试算

衡岳备料组，按楼栋汇总井道测量后的包材采购需求。 历史楼栋测量与实际领用片数，以及新楼栋待备料读数。

- 历史异常领料会拉偏普通线性回归
- 同工地混入评估会夸大泛化表现
- 领料员每次手工合并分批估算与包装取整

采购按工地收到余量和包数，超训练范围的批次标记复查。

## 模型与模块

算法为 Huber 回归与分组留出对比。主要业务模块为井道测量、批次试算、采购备料单。输出用于模拟采购备料估算，不提供安装尺寸指令。

## 启动与接口

业务入口为 FastAPI JSON 与 CSV。`/api/openapi.json` 提供接口契约，`/api/spec` 提供本项目列名、参数范围和请求示例参数。

| 服务 | 作用 | 本机映射 |
|---|---|---|
| gateway | Nginx API 反向代理 | `127.0.0.1:18464` |
| backend | FastAPI 认证、台账、运行和审计 | `127.0.0.1:19464` |
| worker | 顺序处理分析任务并提交结果 | 容器网络 |
| db | PostgreSQL 持久化 | `127.0.0.1:17964` |
| redis | 唤醒计算 worker | 容器网络 |

`Docker Compose` 中 API 和 worker 使用同一本地 Python 3.11 镜像。数据库负责保存任务，Redis 用于唤醒，worker 同时轮询待办。演示模式启动时初始化一次，也可手工运行 `docker compose exec -T backend python -m scripts.seed_demo`。修改 JWT 密钥可在 `.env` 设置 `JWT_SECRET`。数据库演示配置和绑定均面向本机；`SEED_DEMO=false` 时不会自动创建演示账号或台账。此版本每栈运行一个 worker。

| 账号 | 权限 |
|---|---|
| `analyst@demo.local` | 导入、查看原始台账、提交分析、查看结果 |
| `admin@demo.local` | 分析员权限，以及批准或退回结果、查审计 |
| `viewer@demo.local` | 看台账摘要、获批结果及正式导出 |

三个演示账号的口令均为 `Demo-2611!`。

```bash
cp .env.example .env
docker compose up -d --build --wait
curl -fsS http://127.0.0.1:18464/api/health
```

可用下面的脚本验证三个登录，取原始 CSV 并重新导入。重复导入同名台账会返回 409。

```bash
#!/usr/bin/env bash
set -euo pipefail
base=http://127.0.0.1:18464/api
login() {
  curl -fsS "$base/auth/login" -H 'Content-Type: application/json'     --data "{\"email\":\"$1@demo.local\",\"password\":\"Demo-2611!\"}" |
    python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])'
}
analyst=$(login analyst)
admin=$(login admin)
viewer=$(login viewer)
curl -fsS "$base/spec"
curl -fsS "$base/datasets/demo.csv" -H "Authorization: Bearer $analyst" -o /tmp/yangyang-guide-shims-demo.csv
python3 -c 'import json,sys; print(json.dumps({"name":"验收回导台账","csv":open(sys.argv[1],encoding="utf-8-sig").read()}))'   /tmp/yangyang-guide-shims-demo.csv | curl -fsS "$base/datasets" -H "Authorization: Bearer $analyst"   -H 'Content-Type: application/json' --data-binary @-
```

## 一班的验收流程

1. 08:20，分析员导入 `yangyang-guide-shims-demo.csv` 的演示副本，记录 `POST /api/datasets` 返回的 `id` 和校验值。
2. 08:25，核对 `GET /api/datasets/{id}?limit=3` 的读数和 `/api/spec` 的参数。
3. 08:30，调用 `POST /api/runs`，发送 `{"dataset_id": 2, "label": "交班试算", "settings": {}}`，替换为实际导入 ID。空设置使用项目默认参数。
4. 08:31，轮询 `GET /api/runs/{run_id}` 至 `completed` 或 `failed`，核对 `metrics`、`items`、`details`。
5. 08:40，负责人调用 `POST /api/runs/{run_id}/review`，发送 `{"decision":"approved","note":"已核对输入、计算和业务建议"}`。
6. 08:45，使用查阅账号下载 `GET /api/runs/{run_id}/export/items` 与 `/export/metrics`。写入请求和私有读取需要 `Authorization: Bearer <access_token>`。
7. 08:50，负责人在 `GET /api/audit` 核对导入、排队、执行、完成及复核状态。

状态和角色集中在 `backend/src/constants/workflow.py`，由 API schema、服务和数据表引用。项目模型在 `backend/src/domain`，依次包含数据契约、演示采样、行校验、拟合、评估和业务决策。项目首次在容器数据库运行时由 `backend/migrations/bootstrap.py` 建表。用 `docker compose down` 停止，演示验收完成后可用 `docker compose down -v --remove-orphans` 移除演示卷。
