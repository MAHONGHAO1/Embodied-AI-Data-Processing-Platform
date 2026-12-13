# 发布到 PyPI

首次发版前需配置好 PyPI Trusted Publishing；本仓库的 [.github/workflows/release.yml](../.github/workflows/release.yml) 监听 `v*` tag 推送并**自动触发**构建、PyPI 发布与 GitHub Release 创建（无需再手动点击 `Run workflow`）。

## 一次性配置（仓库所有者在 PyPI 配置，无需在 GitHub 存任何长期 Token）

1. 登录 <https://pypi.org/> 并开启账号 2FA。
2. 打开 <https://pypi.org/manage/account/publishing/>，登记 Trusted Publisher：
   - PyPI Project Name：`robodata-workbench`
   - Owner：`MAHONGHAO1`
   - Repository name：`Embodied-AI-Data-Processing-Platform`
   - Workflow name：`release.yml`
   - Environment name：`pypi`
3. 确认仓库中 [.github/workflows/release.yml](../.github/workflows/release.yml) 的 `environment: pypi` 与上述设置一致。

Trusted Publishing 通过 GitHub OIDC 换取一次性短期凭据，仓库 Secrets 中不需要保存 PyPI 密码或 API Token。

## 每次发版清单（以 `v2.4.0` 为例）

1. **同步完整版本链**（代码版本链由 `tests/test_version_consistency.py` 强制校验，`robodata/web.py` 直接引用 `robodata.__version__`，禁止硬编码版本号字符串）：
   - `pyproject.toml` 的 `version`（修改后运行 `uv lock` 更新 `uv.lock`）
   - `robodata/config.py` 的 `APP_VERSION` 与 `RULE_VERSION`
   - `frontend/package.json` 与 `frontend/package-lock.json` 的 `version`
   - `CHANGELOG.md` 顶部新增 `## v2.4.0` 章节
   - `README.md`、`README.en.md` 与 `docs/RULES.md` 中的当前版本号 / `RULE_VERSION` 说明
2. **本地完整跑通门禁**：

   ```bash
   uv sync --locked --extra all
   uv run --locked --extra all python -m pytest tests/test_version_consistency.py -q
   uv run --locked --extra all ruff check .
   uv run --locked --extra all python -m pytest -q
   uv run --locked --extra all robodata verify-fixtures
   ```

3. **提交并推送 annotated tag（自动触发 `release.yml`）**：

   ```bash
   git tag -a v2.4.0 -m "v2.4.0"
   git push origin main --tags
   ```

4. **等待 GitHub Actions `release` 工作流自动完成**：
   - 校验推送的 Git tag 与 `pyproject.toml` 版本完全一致；
   - 构建前端静态包并写入 `robodata/_frontend_dist`；
   - 构建 sdist 与 wheel，运行 `twine check` 并断言 wheel 内包含 `_frontend_dist/index.html`；
   - 通过 Trusted Publishing 发布到 PyPI，并自动创建/更新附带双平台零命令行启动器的 GitHub Release。
5. **发布后在干净非源码目录验证安装**：

   ```bash
   uv tool install --upgrade "robodata-workbench[all]"
   robodata --version
   robodata doctor
   ```

## 注意事项

- PyPI 正式版本号一旦发布无法覆盖上传（只能 yank），打 tag 前务必先在本地跑过 `tests/test_version_consistency.py` 与完整 `pytest`。
- `twine check` 只校验包元数据与 README 渲染；发版完成后必须在**非源码目录**实测一次 `robodata doctor` 与 `robodata open demo`，确认 wheel 内置前端和演示数据可独立工作。
- 若 Trusted Publishing 鉴权失败，优先核对 PyPI 后台配置的 `Workflow name`（`release.yml`）、`Environment name`（`pypi`）与仓库大小写是否逐字一致。
