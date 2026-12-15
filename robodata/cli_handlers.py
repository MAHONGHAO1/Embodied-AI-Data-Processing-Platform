"""Command handlers for the `robodata` CLI entry point."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import time
from urllib.parse import quote

from . import config
from .config import APP_VERSION, EPISODES, parse_episode_range
from .mcp_server import cmd_mcp
from .sources import DEFAULT_HDF5_ROOT


def _resolve_default_data_root(args: argparse.Namespace) -> None:
    if args.data_root is not None or getattr(args, "hf_repo", None):
        return
    if args.source == "converted":
        from .conversion import latest_export

        available = latest_export()
        if not available:
            raise ValueError("没有可用的已验证转换输出，请先运行 convert")
        args.data_root = Path(available["output_path"])
    else:
        args.data_root = config.default_data_root()


def cmd_adapters(args: argparse.Namespace) -> int:
    from .cli_studio_check import run_universal_adapters_cli

    return run_universal_adapters_cli(args)


def cmd_desktop_shortcut(args: argparse.Namespace) -> int:
    from .studio.desktop_launcher import create_desktop_shortcut

    res = create_desktop_shortcut(target_dir=args.target_dir, port=args.port)
    if args.as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    elif not args.quiet:
        print(f"已生成桌面快捷启动图标：{res['shortcut_path']}")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    from .doctor import run_doctor

    report = run_doctor()
    if args.quiet:
        report = {
            "ok": report["ok"],
            "app_version": report["app_version"],
            "failed": [item for item in report["checks"] if item["status"] == "fail"],
            "warnings": [item for item in report["checks"] if item["status"] == "warn"],
        }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


def cmd_status(args: argparse.Namespace) -> int:
    from .status import status

    value = status(args.business_root, args.runs_root)
    if args.as_json:
        print(json.dumps(value, ensure_ascii=False, indent=2, default=str))
    else:
        print(f"版本：{value['app']} {value['version']}")
        print(f"运行：{value['runs']['counts']}")
        print(f"磁盘：free {value['disk']['free_gib']} GiB / {round(value['disk']['total_bytes'] / 1024 ** 3, 2)} GiB")
        print(f"可清理：{value['gc']['candidate_count']} 个目录 / {value['gc']['candidate_bytes']} bytes")
    return 0


def cmd_gc(args: argparse.Namespace) -> int:
    from .gc import apply, scan
    from .layout import Layout

    layout = Layout.current(args.business_root, args.runs_root)
    value = apply(layout, keep_last=args.keep_last) if args.apply else scan(layout, keep_last=args.keep_last)
    if args.as_json:
        print(json.dumps(value, ensure_ascii=False, indent=2, default=str))
        return 0
    items = value.get("deleted", value.get("candidates", []))
    for item in items:
        print(f"{item['run_id']}  {item['status']:<20}  {item['bytes']:>12}  {item['reason']}")
    if args.apply:
        print(f"已删除 {len(value['deleted'])} 个目录，释放 {value['freed_bytes']} bytes")
    else:
        print(f"预览 {len(items)} 个目录；加 --apply 才会删除")
    return 0


def cmd_verify_fixtures(args: argparse.Namespace) -> int:
    from .fixture_check import render_table, run_suite

    result = run_suite(args.root)
    if args.as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    else:
        print(render_table(result))
    return 0 if result["ok"] else 1


def cmd_convert_or_verify(args: argparse.Namespace) -> int:
    from .runtime import start_run, wait_run

    request: dict = {"kind": "conversion", "input_path": str(args.input.resolve())}
    if args.output_root:
        request["output_root"] = str(args.output_root.resolve())
    if args.command == "verify-export":
        request.update(verify_only=True, export_path=str(args.export.resolve()))
    run_id = start_run(request, runs_root=args.runs_root)
    print(f"运行编号：{run_id}", flush=True)
    state = wait_run(run_id, runs_root=args.runs_root, timeout=900)
    keys = ("run_id", "status", "message", "output_path", "report_path", "verification_path")
    print(json.dumps({k: state.get(k) for k in keys}, ensure_ascii=False, indent=2))
    return 0 if state["status"] == "completed" else 1


def cmd_fetch_hdf5(args: argparse.Namespace) -> int:
    from .sources import fetch_hdf5

    print(str(fetch_hdf5(args.data_root or DEFAULT_HDF5_ROOT, proxy=args.proxy, progress=print)))
    return 0


def cmd_fetch_sample(args: argparse.Namespace) -> int:
    if args.source == "robomimic":
        if args.episodes or args.verify_only:
            raise ValueError("--episodes / --verify-only 仅适用于 SO-100 样本")
        return cmd_fetch_hdf5(args)
    from .source import fetch_sample, verify_manifest, verify_sample

    root = args.data_root or config.default_data_root()
    episodes = parse_episode_range(args.episodes, EPISODES) if args.episodes else None
    if args.verify_upstream and not args.verify_only:
        raise ValueError("--verify-upstream 必须与 --verify-only 一起使用")
    if args.verify_only:
        report = (
            verify_sample(root, episodes=episodes, proxy=args.proxy, endpoint=args.endpoint)
            if args.verify_upstream
            else verify_manifest(root, episodes=episodes)
        )
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["ok"] else 1
    manifest = fetch_sample(
        root,
        proxy=args.proxy,
        episodes=episodes,
        endpoint=args.endpoint,
        progress=lambda *parts: print(*parts, flush=True),
    )
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


def cmd_inspect(args: argparse.Namespace) -> int:
    from .cli_studio_check import inspect_universal_episode
    from .dataset import load_episode

    _resolve_default_data_root(args)
    universal = inspect_universal_episode(args.data_root, args.episode)
    if universal is not None:
        print(json.dumps(universal, ensure_ascii=False, indent=2, default=str))
        return 0
    episode = load_episode(args.data_root, args.episode)
    payload = {
        "episode_index": episode.episode_index,
        "rows": len(episode.table),
        "expected_length": episode.expected_length,
        "fps": episode.fps,
        "fields": list(episode.table.columns),
        "state_names": episode.state_names,
        "action_names": episode.action_names,
        "source": episode.source,
        "task": episode.metadata.get("episode", {}),
        "video": str(episode.video_path),
        "video_start_time": episode.video_start_time,
        "video_end_time": episode.video_end_time,
        "semantics": "保留来源分量顺序及动作表示；不额外转换坐标或推定单位。",
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    return 0


def cmd_make_failure_demo(args: argparse.Namespace) -> int:
    from .demo import create_failure_demo, read_demo_manifest

    target = create_failure_demo(args.data_root or config.default_data_root(), args.target, scenario=args.scenario)
    manifest = read_demo_manifest(target)
    print(
        json.dumps(
            {
                "演示目录": str(target),
                "数据类型": "故障注入测试副本",
                "说明": manifest["description"],
                "注入清单": manifest["injections"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_runs(args: argparse.Namespace) -> int:
    from .runtime import list_runs

    print(json.dumps(list_runs(runs_root=args.runs_root), ensure_ascii=False, indent=2, default=str))
    return 0


def cmd_show_run(args: argparse.Namespace) -> int:
    from .runtime import get_run, read_events

    value = (
        read_events(args.run_id, runs_root=args.runs_root)
        if args.events
        else get_run(args.run_id, runs_root=args.runs_root)
    )
    print(json.dumps(value, ensure_ascii=False, indent=2, default=str))
    return 0


def cmd_merge(args: argparse.Namespace) -> int:
    from .studio.merge import merge_lerobot_datasets, probe_merge_sources

    if args.probe_only:
        report = probe_merge_sources(args.sources)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["can_merge"] else 3
    if args.output is None:
        raise ValueError("执行合并必须通过 -o / --output 指定输出目录（若仅预检请加 --probe-only）")

    cam_remaps: dict[int, dict[str, str]] = {}
    for item in args.camera_remap:
        if ":" not in item or "=" not in item:
            raise ValueError(f"无效的 --camera-remap 格式（应为 src_idx:old=new）：{item}")
        idx_part, mapping_part = item.split(":", 1)
        old_c, new_c = mapping_part.split("=", 1)
        cam_remaps.setdefault(int(idx_part.strip()), {})[old_c.strip()] = new_c.strip()

    task_ov: dict[int, str] = {}
    for item in args.task_override:
        if "=" not in item:
            raise ValueError(f"无效的 --task-override 格式（应为 src_idx=任务描述）：{item}")
        idx_part, text_part = item.split("=", 1)
        task_ov[int(idx_part.strip())] = text_part.strip()

    result = merge_lerobot_datasets(
        args.sources,
        output_dir=args.output,
        mode=args.mode,
        camera_remaps=cam_remaps or None,
        task_overrides=task_ov or None,
        min_frames=args.min_frames,
        skip_short=args.skip_short,
        val_ratio=args.val_ratio,
        target_width=args.target_width,
        target_height=args.target_height,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def _warn_stale_frontend_dist() -> None:
    from .config import IS_SOURCE_CHECKOUT, PROJECT_ROOT

    if not IS_SOURCE_CHECKOUT:
        return
    dist_html = PROJECT_ROOT / "frontend" / "dist" / "index.html"
    src_dir = PROJECT_ROOT / "frontend" / "src"
    if not (dist_html.is_file() and src_dir.is_dir()):
        return
    try:
        dist_mtime = dist_html.stat().st_mtime
        newest_src = max((p.stat().st_mtime for p in src_dir.rglob("*") if p.is_file()), default=0.0)
        if newest_src > dist_mtime + 2.0:
            print(
                "警告：检测到 frontend/dist 编译产物早于最新前端源码！请在 frontend/ 执行 `npm ci && npm run build`，"
                '或改用 PyPI 安装：`pip install --upgrade --force-reinstall "robodata-workbench[all]"`。',
                flush=True,
            )
    except OSError:
        pass


def _configure_open_env(args: argparse.Namespace, chosen_port: int) -> None:
    from .studio.fs import normalize_user_path, validate_local_or_nas_path

    os.environ["ROBODATA_WEB_HOST"] = args.host
    os.environ["ROBODATA_WEB_PORT"] = str(chosen_port)
    if getattr(args, "app", False):
        os.environ["ROBODATA_DESKTOP_APP"] = "1"
    else:
        os.environ.pop("ROBODATA_DESKTOP_APP", None)
    if args.allow_remote_browse:
        os.environ["ROBODATA_ALLOW_REMOTE_BROWSE"] = "1"
    else:
        os.environ.pop("ROBODATA_ALLOW_REMOTE_BROWSE", None)

    if args.hf_repo:
        os.environ["ROBODATA_STUDIO_OPEN_KIND"] = "hf_repo"
        os.environ["ROBODATA_STUDIO_OPEN_TARGET"] = args.hf_repo.strip()
    elif args.target:
        if str(args.target).strip().lower() == "demo":
            os.environ["ROBODATA_STUDIO_OPEN_KIND"] = "demo"
            os.environ["ROBODATA_STUDIO_OPEN_TARGET"] = "demo"
        else:
            validate_local_or_nas_path(args.target)
            os.environ["ROBODATA_STUDIO_OPEN_KIND"] = "local"
            os.environ["ROBODATA_STUDIO_OPEN_TARGET"] = str(normalize_user_path(args.target))
    else:
        os.environ.pop("ROBODATA_STUDIO_OPEN_KIND", None)
        os.environ.pop("ROBODATA_STUDIO_OPEN_TARGET", None)


def _build_open_cli_args(args: argparse.Namespace) -> list[str]:
    out = ["open", "--host", str(args.host), "--port", str(args.port)]
    if args.hf_repo:
        out.extend(["--hf-repo", str(args.hf_repo)])
    if args.no_browser:
        out.append("--no-browser")
    if getattr(args, "app", False):
        out.append("--app")
    if getattr(args, "notify_error", False):
        out.append("--notify-error")
    if args.allow_remote_browse:
        out.append("--allow-remote-browse")
    if args.target:
        out.append(str(args.target))
    return out


def _build_reuse_url(args: argparse.Namespace, port: int) -> str:
    from .studio.desktop_lifecycle import issue_desktop_open_token
    from .studio.desktop_window import format_http_url
    from .studio.fs import normalize_user_path, validate_local_or_nas_path

    base = format_http_url(args.host, port)
    if args.hf_repo:
        tok = issue_desktop_open_token("hf_repo", args.hf_repo.strip())
        return f"{base}?open_token={quote(tok, safe='')}"
    if args.target:
        raw = str(args.target).strip()
        if raw.lower() == "demo":
            tok = issue_desktop_open_token("demo", "demo")
            return f"{base}?open_token={quote(tok, safe='')}"
        validate_local_or_nas_path(raw)
        tok = issue_desktop_open_token("local", str(normalize_user_path(raw)))
        return f"{base}?open_token={quote(tok, safe='')}"
    return base


def cmd_open(args: argparse.Namespace) -> int:
    from .config import ensure_clean_runtime_caches
    from .studio.desktop_window import (
        find_running_studio_port,
        format_http_url,
        notify_desktop_launch_error,
        open_app_window,
        run_desktop_app_server,
        spawn_detached_open_process,
        wait_and_open_window,
    )
    from .studio.fs import (
        format_ssh_tunnel_hint,
        is_headless_or_ssh,
        is_loopback_host,
        pick_available_port,
    )

    app_mode = bool(getattr(args, "app", False))
    detach_mode = bool(getattr(args, "detach", False))
    notify_err = bool(getattr(args, "notify_error", False))
    headless_ssh = is_headless_or_ssh()

    if app_mode and is_loopback_host(args.host):
        running_port = find_running_studio_port(args.host, args.port)
        if running_port is not None:
            reuse_url = _build_reuse_url(args, running_port)
            print(f"检测到本机已在运行 RoboData Studio（{reuse_url}），已直接复用并打开窗口。", flush=True)
            if not args.no_browser and not headless_ssh:
                open_app_window(reuse_url)
            return 0

    try:
        import uvicorn
    except ModuleNotFoundError:
        err_msg = '启动 RoboData Studio 网页工作台需要安装可选依赖，请执行：pip install "robodata-workbench[web]"（或 [all]）'
        print(err_msg, file=sys.stderr)
        if notify_err:
            notify_desktop_launch_error(err_msg)
        return 1

    if detach_mode and not headless_ssh:
        return spawn_detached_open_process(_build_open_cli_args(args))

    chosen_port, shifted = pick_available_port(args.host, args.port)
    if shifted:
        print(f"提示：端口 {args.port} 已被占用，已自动顺延至 {chosen_port}", flush=True)
    _configure_open_env(args, chosen_port)

    cache_cleanup = ensure_clean_runtime_caches()
    if cache_cleanup.get("cleaned"):
        prev_v = cache_cleanup.get("previous_version") or "legacy"
        print(
            f"检测到版本更新（{prev_v} -> v{APP_VERSION}），已自动清理旧版运行时缓存（exports/ 导出成品已保留）。",
            flush=True,
        )
    _warn_stale_frontend_dist()

    url = format_http_url(args.host, chosen_port)
    print(f"RoboData Studio v{APP_VERSION} 已启动：{url}（监听 {args.host}:{chosen_port}）", flush=True)
    if headless_ssh:
        print(
            f"检测到无头/SSH 环境，已跳过自动弹浏览器。请在本机终端执行转发后访问 {url}：\n  {format_ssh_tunnel_hint(chosen_port)}",
            flush=True,
        )
    elif not is_loopback_host(args.host) and not args.allow_remote_browse:
        print(
            "安全提示：--host 非本机回环时默认关闭目录浏览器（推荐改用 ssh -L，或在可信内网加 --allow-remote-browse）。",
            flush=True,
        )

    if app_mode:
        return run_desktop_app_server(
            uvicorn,
            host=args.host,
            port=chosen_port,
            url=url,
            open_window=(not args.no_browser and not headless_ssh),
        )

    if not args.no_browser and not headless_ssh:
        browser_host = "127.0.0.1" if args.host in {"0.0.0.0", "::", ""} else args.host
        wait_and_open_window(browser_host, chosen_port, url, app_mode=False)
    uvicorn.run("robodata.web:app", host=args.host, port=chosen_port, reload=False)
    return 0


def _resolve_check_input(args: argparse.Namespace) -> list[int] | None:
    if args.hf_repo and args.data_root is not None:
        raise ValueError("--hf-repo 与 --data-root 不能同时指定")
    _resolve_default_data_root(args)
    if args.hf_repo:
        from .hf_hub import fetch_hf_dataset

        hf_meta = fetch_hf_dataset(
            args.hf_repo,
            revision=args.hf_revision,
            cache_dir=args.cache_dir,
            endpoint=args.endpoint,
            proxy=args.proxy,
            episodes=args.episodes,
            max_episodes=args.max_episodes,
            skip_video=args.skip_video,
            progress=lambda msg: print(msg, flush=True),
        )
        args.data_root = Path(hf_meta["data_root"])
        return hf_meta["episode_indices"]
    if args.episodes or args.max_episodes is not None:
        if args.max_episodes is not None and args.max_episodes < 1:
            raise ValueError("--max-episodes 必须大于等于 1")
        from .cli_studio_check import _safe_detect_format
        from .dataset import load_metadata
        from .studio.formats import FRAME_NATIVE_FORMATS

        resolved_root = args.data_root.resolve()
        if _safe_detect_format(resolved_root) in FRAME_NATIVE_FORMATS:
            return None
        meta = load_metadata(resolved_root, allow_generic_v2=True, allow_no_video=True)
        all_indices = list(meta["episode_indices"])
        selected = parse_episode_range(args.episodes, all_indices) if args.episodes else all_indices
        return selected[: args.max_episodes] if args.max_episodes is not None else selected
    return None


def _emit_check_outputs(args: argparse.Namespace, report: dict, report_path: str, output_dir: Path) -> None:
    if args.emit_contract:
        from .contract import write_contract

        written = write_contract(report, args.emit_contract)
        print(json.dumps({"contract": written}, ensure_ascii=False))
    if args.format in {"junit", "sarif"}:
        from .ci_output import to_junit, to_sarif

        rendered = to_junit(report) if args.format == "junit" else to_sarif(report)
        suffix = "xml" if args.format == "junit" else "sarif"
        filename = f"quality_{args.format}.{suffix}"
        run_ci_path = Path(report_path).with_name(filename)
        run_ci_path.write_text(rendered, encoding="utf-8")
        output_dir.mkdir(parents=True, exist_ok=True)
        out_ci_path = output_dir / filename
        if out_ci_path.resolve() != run_ci_path.resolve():
            out_ci_path.write_text(rendered, encoding="utf-8")
        print(json.dumps({"ci_format": args.format, "ci_output": str(out_ci_path)}, ensure_ascii=False))


def cmd_check(args: argparse.Namespace) -> int:
    from .cli_studio_check import run_inprocess_or_universal_check
    from .runtime import get_run, start_run

    selected_indices = _resolve_check_input(args)
    output_dir = (args.output or config.default_report_root()).resolve()
    fast_res = run_inprocess_or_universal_check(
        args,
        selected_indices=selected_indices,
        output_dir=output_dir,
    )
    if fast_res is not None:
        run_id, report, report_file = fast_res
        report_path: str | None = str(report_file)
        state = get_run(run_id, runs_root=args.runs_root, mark_interrupted=False)
        print(f"运行编号：{run_id}", flush=True)
    else:
        run_request: dict = {
            "kind": "quality",
            "data_root": str(args.data_root.resolve()),
            "check_video": not args.skip_video,
            "output_dir": str(output_dir),
            "timeouts": {"default": args.node_timeout, "video_decode": args.video_timeout},
            "execution_demo": args.execution_demo,
        }
        if selected_indices is not None:
            run_request["episode_indices"] = selected_indices
        if args.max_step_delta is not None:
            run_request["params"] = {"max_step_delta": args.max_step_delta}
        run_id = start_run(run_request, runs_root=args.runs_root)
        print(f"运行编号：{run_id}", flush=True)
        state = get_run(run_id, runs_root=args.runs_root)
        while state["status"] in {"queued", "running"}:
            time.sleep(0.15)
            state = get_run(run_id, runs_root=args.runs_root)
        report_path = state.get("report_path")
        report = (
            json.loads(Path(report_path).read_text(encoding="utf-8"))
            if report_path and Path(report_path).is_file()
            else None
        )
    print(
        json.dumps(
            {
                "run_id": run_id,
                "status": state["status"],
                "summary": report["summary"] if report else None,
                "studio_summary": report.get("studio_summary") if report else None,
                "report_path": report_path,
                "artifacts": state.get("artifacts"),
                "message": state.get("message", ""),
            },
            ensure_ascii=False,
            indent=2,
            default=str,
        )
    )
    if state["status"] in {"failed", "interrupted"} or report is None:
        return 1
    _emit_check_outputs(args, report, str(report_path), output_dir)
    summary = report["summary"]
    if summary.get("load_failure_count", 0):
        return 2
    if summary.get("data_issue_count", 0):
        return 3
    if args.fail_on_incomplete and summary.get("not_checked_count", 0):
        return 4
    return 0


COMMAND_HANDLERS = {
    "adapters": cmd_adapters,
    "desktop-shortcut": cmd_desktop_shortcut,
    "doctor": cmd_doctor,
    "status": cmd_status,
    "gc": cmd_gc,
    "verify-fixtures": cmd_verify_fixtures,
    "convert": cmd_convert_or_verify,
    "verify-export": cmd_convert_or_verify,
    "fetch-hdf5": cmd_fetch_hdf5,
    "fetch-sample": cmd_fetch_sample,
    "inspect": cmd_inspect,
    "make-failure-demo": cmd_make_failure_demo,
    "runs": cmd_runs,
    "show-run": cmd_show_run,
    "merge": cmd_merge,
    "open": cmd_open,
    "check": cmd_check,
    "mcp": cmd_mcp,
}
