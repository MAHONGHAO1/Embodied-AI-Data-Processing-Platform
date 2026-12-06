# 发布到 PyPI

第一次发布前必须把 Trusted Publishing 凭据配好；本仓库的 [.github/workflows/release.yml](../.github/workflows/release.yml) 采用手动触发（`workflow_dispatch`），防止未就绪的 tag 自动触发发布报错。

## 一次性配置（由仓库所有者操作，不需要把密码或 token 交给任何人）

1. 注册并登录 <https://pypi.org/>，开启 2FA（强制）。
2. 打开 <https://pypi.org/manage/account/publishing/>，添加一个 Trusted Publisher：
   - PyPI Project Name：`robodata-workbench`
   - Owner：`MAHONGHAO1`
   - Repository name：`Embodied-AI-Data-Processing-Platform`
   - Workflow name：`release.yml`
   - Environment name：`pypi`
3. 确认 GitHub 仓库的 `release` workflow 已存在（[.github/workflows/release.yml](../.github/workflows/release.yml)）。

Trusted Publishing 用 OIDC 换临时凭据，不需要在 GitHub 里存 token，也不需要把密码发给别人。

## 每次发版

1. 同步全部版本链位置（由 `tests/test_version_consistency.py` 强制校验）：
   - `pyproject.toml` 的 `version`（并执行 `uv lock` 更新锁文件）
   - `robodata/config.py` 的 `APP_VERSION`
   - `robodata/web.py` 的 `FastAPI(..., version=...)` 与 `/api/health` 返回的 `version`
   - `frontend/package.json` 的 `version` 与 `frontend/src/App.tsx` 顶栏版本号
2. 在 [CHANGELOG.md](../CHANGELOG.md) 顶部新增对应 `## vX.Y.Z` 章节。
3. 本地完整跑一遍门禁：

   ```bash
   uv run --locked python -m pytest tests/test_version_consistency.py -q
   uv run --locked ruff check .
   uv run --locked python -m pytest -q
   uv run --locked robodata verify-fixtures
   ```

4. 提交并打 annotated tag，推送到远端后，在 GitHub Actions 页面对 `release` workflow（`workflow_dispatch`）选择对应分支或 tag 手动触发发布：

   ```bash
   git tag -a v0.19.1 -m "v0.19.1"
   git push origin main --tags
   ```

5. workflow 会：在 tag ref 上校验 tag 与 `pyproject.toml` 版本一致 → 构建 sdist/wheel → `twine check` → 用 Trusted Publishing 发布到 PyPI。
6. 发布后在干净环境验证：

   ```bash
   uv tool install --upgrade robodata-workbench
   robodata --version
   robodata doctor
   ```

## 注意

- PyPI 版本号发出去不能删，只能 yank。发版前把 `name`、`version`、README 渲染、`[tool.hatch.build.targets.wheel] packages` 核对一遍。
- `twine check` 只检查 README 渲染与元数据，不检查包能不能装；发布后一定在非源码目录跑一次 `robodata doctor` 与 `robodata check`。
- 如果 Trusted Publishing 报错，先核对 workflow 文件名、environment 名、仓库名三者与 PyPI 页面完全一致。
