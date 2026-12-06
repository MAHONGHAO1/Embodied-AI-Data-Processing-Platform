# 参与贡献

`RoboData` 用于提供可追溯、可复现的具身机器人演示数据交付前质检、LeRobot 转换与本地检视工作台。欢迎提 issue 与改进建议；提交 PR 前请先开 issue 讨论。

## 请先读边界

- 可选 Web 工作台（`[web]`）**只在本机 `127.0.0.1` 运行**，不提供公网交互实例；原始输入数据始终只读。
- 逐路相机视频时间映射检查只验证文件级 PTS 与采样时间对应，**不代表相机硬件同步**。
- 不接受把合成夹具、模拟结果或人为注入样本写成真实采集数据结论的改动。

## 本地复现与自检

```bash
# Python（3.10–3.12）：安装锁定依赖（含可选 [web] 与开发依赖）
uv sync --locked --extra web
uv run --locked ruff check .
uv run --locked robodata verify-fixtures
uv run --locked python -m pytest -q

# 前端（Node.js 24 LTS）
npm --prefix frontend ci
npm --prefix frontend test -- --run
npm --prefix frontend run build
```

本地工作台健康检查：`http://127.0.0.1:8765/api/health`。

## 提 issue 时请附

1. 版本号与使用的入口（`robodata` CLI 命令或 `[web]` React 工作台）
2. 可重复的复现步骤
3. 期望行为与实际行为
4. OS、Python / Node.js 版本、相关日志或截图

## 变更约定

- 保持 CLI 退出码契约、API 契约、质检判据口径与能力边界清晰；若调整判据阈值，须同步递增 `RULE_VERSION` 并更新 [docs/RULES.md](docs/RULES.md)、[README.md](README.md)、[README.zh-CN.md](README.zh-CN.md) 与 [CHANGELOG.md](CHANGELOG.md)。
- 文档中的相对链接必须指向仓库内真实存在的文件。
- 前端样式改动请沿用 `frontend/src/styles.css` 中已固化的设计 token。

许可证：MIT，见 [LICENSE](LICENSE)。
