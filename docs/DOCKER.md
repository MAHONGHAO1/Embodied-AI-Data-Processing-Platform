# Docker / Linux 容器运行说明

这个镜像的目标很直接：把**本地单用户 RoboData Studio 与 CLI 质检工具**打包进干净的 Linux 容器，开箱自带前端构建产物、`ffmpeg` 和全部六种格式解析依赖，不依赖宿主机 Python 或 Node.js 环境。

## 构建与运行

```bash
docker build -t robodata-workbench:local .
docker run --rm -p 127.0.0.1:8765:8765 robodata-workbench:local
```

浏览器打开 `http://127.0.0.1:8765/`。

- 宿主机端口默认只绑定到 `127.0.0.1:8765`（本机回环；远端 Linux 服务器推荐通过 `ssh -L 8765:127.0.0.1:8765 user@server` 转发访问）。
- 容器内预设环境变量：`ROBODATA_WEB_HOST=0.0.0.0`、`ROBODATA_WEB_PORT=8765`、`ROBODATA_ALLOW_REMOTE_BROWSE=1`、`ROBODATA_HOME=/app/work`，使得 Docker 端口映射可达且工作台内目录选择器（`/api/studio/fs/browse`）开箱可用。
- 前端静态产物在构建期直接打入 `.venv` 内的 `robodata/_frontend_dist`，从任意工作目录启动都能正常托管页面；容器内同时安装了轻量 `ffmpeg`，供视频流探测与 H.264 重编码使用。

## 挂载宿主机数据与工作目录

直接用 `docker run` 挂载宿主机目录：

```bash
mkdir -p docker-work docker-data
docker run --rm -p 127.0.0.1:8765:8765 \
  -v "$PWD/docker-work:/app/work" \
  -v "$PWD/docker-data:/app/data" \
  robodata-workbench:local
```

或使用仓库根目录的 `docker-compose.yml`（仅包含单个 `web` 服务）：

```bash
docker compose up --build
```

`docker-compose.yml` 行为说明：

- **单一 `web` 容器**：运行 FastAPI + React 同源工作台（`/app/.venv/bin/python -m robodata.web`），不存在额外的后台 `worker` 容器或数据库队列进程；
- **端口绑定**：固定 `127.0.0.1:8765:8765`；
- **双卷挂载**：同时挂载 `./docker-work:/app/work`（配方缓存、报告与导出目录）和 `./docker-data:/app/data`（待质检或清洗的本地数据集）；
- **权限兼容**：镜像内预先创建 `/app/work`、`/app/data`、`/app/reports` 并设为 `0777` 权限，无论使用默认非特权用户 `USER robodata`（UID `10001`）还是传入 `--user $(id -u):$(id -g)` 挂载宿主机目录，都不会触发 `PermissionError`。

在运行中的容器内执行 CLI 质检或反例集回归：

```bash
docker exec robodata /app/.venv/bin/robodata verify-fixtures
docker exec robodata /app/.venv/bin/robodata check --data-root /app/data/<your_dataset> --output /app/work/report
```

## CI 验证范围

`.github/workflows/acceptance.yml` 中的 `docker-linux` 任务在 `ubuntu-latest` 上自动执行以下检查：

1. 执行 `docker build` 构建完整多阶段镜像（Node 24 前端构建 + Python 3.12 `uv sync --locked --no-dev --extra all --no-editable`）；
2. 在 `127.0.0.1:8765` 启动容器并轮询 `/api/health`；
3. 校验健康检查返回 `status == "ok"`、`scope == "container"`，且 `version` 与 `pyproject.toml` 完全一致；
4. 请求 `/` 确认内置 React 前端页面正常返回；
5. 在容器内运行 `/app/.venv/bin/robodata verify-fixtures`，验证全部 8 个已知坏样本（`8/8`）命中预期规则。

（注：`acceptance.yml` 中的 `linux-conversion` 任务是在 Ubuntu 宿主机上验证 `tools/conversion` 隔离环境，不在本容器镜像内运行。）

## 明确边界

- 本容器面向单机或可信内网单用户场景，内置无账号鉴权、无多租户隔离，请勿直接将 `8765` 端口暴露在公网网卡上。
- 镜像保持精简，不打包 PyTorch、CUDA 或 `tools/conversion` 训练/官方转换环境，也不做云端训练调度。
