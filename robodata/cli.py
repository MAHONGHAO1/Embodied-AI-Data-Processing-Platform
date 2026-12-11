"""Console entry points; use the same readers and checks as the web application."""
import argparse
import json
from pathlib import Path
import sys
import time

from . import config
from .config import APP_VERSION, EPISODES, RULE_VERSION, parse_episode_range
from .sources import DEFAULT_HDF5_ROOT, HDF5_PATH


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(
        prog="robodata",
        description="RoboData — Pre-delivery quality gate, LeRobot converter, and local workbench",
    )
    parser.add_argument(
        "-V", "--version",
        action="version",
        version=f"robodata {APP_VERSION} (rules {RULE_VERSION})",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    fetch = sub.add_parser("fetch-sample", help="获取固定版本的公开任务（默认 5 条）")
    fetch.add_argument('--source', choices=('so100', 'robomimic'), default='so100')
    fetch.add_argument("--data-root", type=Path, default=None)
    fetch.add_argument("--episodes", default=None,
                       help="SO-100 episode 范围，如 0-1；缺省用 ROBODATA_SO100_EPISODES 或 0-4")
    fetch.add_argument("--verify-only", action="store_true",
                       help="只校验本地样本与来源清单，不下载")
    fetch.add_argument("--verify-upstream", action="store_true",
                       help="配合 --verify-only，联网复核固定 revision 的上游文件标识")
    fetch.add_argument("--proxy", default=None, help="可选进程级 HTTP(S) 代理；不保存、不修改系统配置")
    fetch.add_argument("--endpoint", default=None,
                       help="下载传输端点，默认 huggingface.co；镜像只改变传输路径，revision 与哈希校验不变")
    hdf = sub.add_parser('fetch-hdf5', help='获取固定版本 robomimic 仿真 HDF5 测试样本')
    hdf.add_argument('--data-root', type=Path, default=DEFAULT_HDF5_ROOT)
    hdf.add_argument('--proxy', default=None)
    inspect = sub.add_parser("inspect", help="读取一条任务，打印字段与样本统计")
    inspect.add_argument('--source', choices=('so100', 'converted'), default='so100')
    inspect.add_argument("--data-root", type=Path, default=None)
    inspect.add_argument("--episode", type=int, default=0)
    check = sub.add_parser("check", help="校验本地或 HuggingFace 上的 LeRobot v2/v3 数据集并输出质检报告")
    check.add_argument('--source', choices=('so100', 'converted'), default='so100')
    check.add_argument("--data-root", type=Path, default=None,
                       help="本地 LeRobot v2.0/v3.0 数据目录；未传 --hf-repo 时缺省用内置样本")
    check.add_argument("--hf-repo", default=None,
                       help="直接拉取并校验 HuggingFace 数据集（如 lerobot/pusht）")
    check.add_argument("--hf-revision", default="main",
                       help="配合 --hf-repo 指定分支、tag 或固定 commit SHA（默认 main）")
    check.add_argument("--cache-dir", type=Path, default=None,
                       help="配合 --hf-repo 指定本地缓存根目录（默认 ~/.cache/robodata/hf）")
    check.add_argument("--endpoint", default="https://huggingface.co",
                       help="配合 --hf-repo 指定 HuggingFace 传输端点或镜像")
    check.add_argument("--proxy", default=None, help="配合 --hf-repo 指定进程级 HTTP(S) 代理")
    check.add_argument("--episodes", default=None,
                       help="仅检查指定 Episode 范围（如 0-4 或 0,2,5）")
    check.add_argument("--max-episodes", type=int, default=None,
                       help="仅检查前 N 条 Episode（快速抽检大数据集）")
    check.add_argument("--max-step-delta", type=float, default=None,
                       help="可选物理单帧跳变绝对上限（默认 0 表示仅启用自适应单帧毛刺检测）")
    check.add_argument("--output", type=Path, default=None)
    check.add_argument("--skip-video", action="store_true", help="跳过视频检查；报告明确标为未检查")
    check.add_argument("--node-timeout", type=float, default=60, help="普通节点超时秒数")
    check.add_argument("--video-timeout", type=float, default=120, help="视频解码节点超时秒数")
    check.add_argument("--execution-demo", choices=("none", "video_timeout"), default="none",
                       help="video_timeout：明确标注的人为运行等待演示")
    check.add_argument("--runs-root", type=Path, default=None, help="可选运行记录目录")
    check.add_argument("--format", choices=("json", "junit", "sarif"), default="json",
                       help="额外输出给 CI 的文件：junit 测试面板用，sarif 扫描视图用")
    check.add_argument("--emit-contract", type=Path, default=None,
                       help="把验收结论写进指定目录（QUALITY_REPORT.json/.md），随交付包一起走")
    check.add_argument("--fail-on-incomplete", action="store_true",
                       help="有未执行的判据时也返回非 0（用于把不完整的检查当失败）")
    for name in ('convert', 'verify-export'):
        conversion = sub.add_parser(name, help='HDF5 官方转换' if name == 'convert' else '独立离线官方加载验证')
        conversion.add_argument('--input', type=Path, default=HDF5_PATH)
        conversion.add_argument('--output-root', type=Path, default=None)
        conversion.add_argument('--runs-root', type=Path, default=None)
        if name == 'verify-export':
            conversion.add_argument('--export', type=Path, required=True)
    runs = sub.add_parser("runs", help="列出持久化运行记录")
    runs.add_argument("--runs-root", type=Path, default=None)
    show = sub.add_parser("show-run", help="查看某次运行与日志")
    show.add_argument("run_id")
    show.add_argument("--runs-root", type=Path, default=None)
    show.add_argument("--events", action="store_true", help="输出事件日志")
    suites = sub.add_parser("verify-fixtures", help="一条命令验完全部 known-bad 反例集")
    suites.add_argument("--root", type=Path, default=None, help="故障样本目录，缺省用仓库自带的")
    suites.add_argument("--json", action="store_true", dest="as_json", help="输出机器可读结果")
    demo = sub.add_parser("make-failure-demo", help="从原始样本生成明确标注的故障演示副本")
    demo.add_argument("--data-root", type=Path, default=None, help="完整原始样本目录")
    demo.add_argument("--target", type=Path, default=None, help="独立的空目标目录；默认位于 work 下")
    demo.add_argument("--scenario", choices=("anomalies", "missing_video"), default="anomalies",
                      help="anomalies：数据异常；missing_video：单任务视频缺失")
    adapters = sub.add_parser("adapters", help="列出、探测或预检数据源适配器")
    adapters_sub = adapters.add_subparsers(dest="adapters_command", required=True)
    adapters_sub.add_parser("list", help="列出已注册适配器与声明支持的版本")
    for action, help_text in (("detect", "探测一个本地输入匹配哪个适配器"),
                              ("inspect", "输出匹配适配器的结构预检摘要")):
        command = adapters_sub.add_parser(action, help=help_text)
        command.add_argument("--input", type=Path, required=True)
        command.add_argument("--test-label", default=None, help="仅用于明确标注的故障副本")
    doctor = sub.add_parser("doctor", help="检查 Python、适配器、版本链与转换环境")
    doctor.add_argument("--quiet", action="store_true", help="只输出结论，不展开检查明细")
    status = sub.add_parser("status", help="查看队列、运行目录、磁盘与可清理空间")
    status.add_argument("--business-root", type=Path, default=None)
    status.add_argument("--runs-root", type=Path, default=None)
    status.add_argument("--json", action="store_true", dest="as_json")
    gc = sub.add_parser("gc", help="清理失败/中断且未被引用的运行目录")
    gc.add_argument("--business-root", type=Path, default=None)
    gc.add_argument("--runs-root", type=Path, default=None)
    gc.add_argument("--keep-last", type=int, default=5)
    gc.add_argument("--apply", action="store_true", help="真正删除；缺省只预览")
    gc.add_argument("--json", action="store_true", dest="as_json")
    open_cmd = sub.add_parser("open", help="零拷贝秒开本地数据集、HuggingFace 仓库或内置坏片 Demo 网页工作台")
    open_cmd.add_argument("target", nargs="?", default=None,
                          help="可选本地 LeRobot 数据目录路径（或传入 demo 秒开内置坏片演示集）")
    open_cmd.add_argument("--hf-repo", default=None,
                          help="直接拉取并打开 HuggingFace 数据集（如 lerobot/aloha_static_coffee）")
    open_cmd.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1）")
    open_cmd.add_argument("--port", type=int, default=8765, help="监听端口（默认 8765，占用时自动顺延）")
    open_cmd.add_argument("--no-browser", action="store_true", help="仅启动服务，不自动弹出浏览器")
    open_cmd.add_argument(
        "--allow-remote-browse",
        action="store_true",
        help="配合 --host 0.0.0.0 显式允许局域网目录浏览（仅建议可信内网使用；公网/远程推荐 ssh -L）",
    )
    shortcut_cmd = sub.add_parser("desktop-shortcut", help="在桌面生成免敲命令一键启动图标（Windows/macOS/Linux）")
    shortcut_cmd.add_argument(
        "--target-dir", "--dir", dest="target_dir", type=Path, default=None, help="可选输出目录（默认写入系统桌面）"
    )
    shortcut_cmd.add_argument("--port", type=int, default=8765, help="启动端口（默认 8765）")
    shortcut_cmd.add_argument("--quiet", action="store_true", help="静默生成不打印提示")
    shortcut_cmd.add_argument("--json", action="store_true", dest="as_json", help="输出 JSON 结果")
    merge_cmd = sub.add_parser(
        "merge",
        help="多批次安全合并多个 LeRobot 数据集（支持相机重映射、自动重算 stats.json、规避 FrameTimestampError）",
    )
    merge_cmd.add_argument("sources", nargs="+", type=Path, help="要合并的 2 个及以上本地 LeRobot 数据集目录")
    merge_cmd.add_argument("-o", "--output", type=Path, default=None, help="合并输出目录（必须为空或不存在；--probe-only 时可省略）")
    merge_cmd.add_argument(
        "--mode",
        choices=("safe_sharded", "reencode_h264"),
        default="safe_sharded",
        help="合并视频模式：safe_sharded（默认，极速独立分片零漂移）或 reencode_h264（统一 H.264 整数 PTS 重编码）",
    )
    merge_cmd.add_argument(
        "--camera-remap",
        action="append",
        default=[],
        help="源集相机名映射，格式 src_idx:old_cam=new_cam（可重复传参）",
    )
    merge_cmd.add_argument(
        "--task-override",
        action="append",
        default=[],
        help="按源集覆写任务指令，格式 src_idx=任务描述（可重复传参）",
    )
    merge_cmd.add_argument("--min-frames", type=int, default=1, help="最短轨迹帧数保护（默认 1，设为 16 可防 ACT/Diffusion chunk 崩溃）")
    merge_cmd.add_argument("--skip-short", action="store_true", help="自动跳过短于 --min-frames 的轨迹而非报错")
    merge_cmd.add_argument("--val-ratio", type=float, default=0.0, help="验证集切分比例 [0.0, 0.5)，如 0.1")
    merge_cmd.add_argument("--target-width", type=int, default=None, help="reencode_h264 模式下统一输出宽度（像素）")
    merge_cmd.add_argument("--target-height", type=int, default=None, help="reencode_h264 模式下统一输出高度（像素）")
    merge_cmd.add_argument("--probe-only", action="store_true", help="仅执行兼容预检，不写出合并文件")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")
    try:
        if args.command == 'adapters':
            from .adapters import ADAPTER_CONTRACT_VERSION, descriptors, get_adapter
            from .adapters import detect as detect_sources
            if args.adapters_command == 'list':
                print(json.dumps({"contract_version": ADAPTER_CONTRACT_VERSION,
                                  "adapters": descriptors()}, ensure_ascii=False, indent=2))
                return 0
            path = args.input.expanduser().resolve()
            candidates = detect_sources(path, test_label=args.test_label)
            chosen = next((item for item in candidates if item["supported"]), None)
            if args.adapters_command == 'detect':
                print(json.dumps({"input": str(path), "detected": chosen, "candidates": candidates},
                                 ensure_ascii=False, indent=2))
                return 0 if chosen else 3
            if chosen is None:
                print(json.dumps({"input": str(path), "supported": False, "candidates": candidates},
                                 ensure_ascii=False, indent=2))
                return 3
            preflight = get_adapter(chosen["adapter_id"]).preflight(path, test_label=args.test_label)
            print(json.dumps({"input": str(path), "detection": chosen,
                              "preflight": preflight.to_dict()}, ensure_ascii=False, indent=2))
            return 0 if preflight.supported else 3
        if args.command == 'desktop-shortcut':
            from .studio.desktop_launcher import create_desktop_shortcut
            res = create_desktop_shortcut(target_dir=args.target_dir, port=args.port)
            if args.as_json:
                print(json.dumps(res, ensure_ascii=False, indent=2))
            elif not args.quiet:
                print(f"已生成桌面快捷启动图标：{res['shortcut_path']}")
            return 0
        if args.command == 'doctor':
            from .doctor import run_doctor
            report = run_doctor()
            if args.quiet:
                report = {"ok": report["ok"], "app_version": report["app_version"],
                          "failed": [item for item in report["checks"] if item["status"] == "fail"],
                          "warnings": [item for item in report["checks"] if item["status"] == "warn"]}
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0 if report["ok"] else 1
        if args.command == 'status':
            from .status import status
            value = status(args.business_root, args.runs_root)
            if args.as_json:
                print(json.dumps(value, ensure_ascii=False, indent=2, default=str))
            else:
                print(f"版本：{value['app']} {value['version']}")
                print(f"运行：{value['runs']['counts']}")
                print(f"磁盘：free {value['disk']['free_gib']} GiB / "
                      f"{round(value['disk']['total_bytes'] / 1024 ** 3, 2)} GiB")
                print(f"可清理：{value['gc']['candidate_count']} 个目录 / "
                      f"{value['gc']['candidate_bytes']} bytes")
            return 0
        if args.command == 'gc':
            from .gc import apply, scan
            from .layout import Layout
            layout = Layout.current(args.business_root, args.runs_root)
            value = apply(layout, keep_last=args.keep_last) if args.apply else scan(
                layout, keep_last=args.keep_last)
            if args.as_json:
                print(json.dumps(value, ensure_ascii=False, indent=2, default=str))
            else:
                items = value.get("deleted", value.get("candidates", []))
                for item in items:
                    print(f"{item['run_id']}  {item['status']:<20}  {item['bytes']:>12}  {item['reason']}")
                if args.apply:
                    print(f"已删除 {len(value['deleted'])} 个目录，释放 {value['freed_bytes']} bytes")
                else:
                    print(f"预览 {len(items)} 个目录；加 --apply 才会删除")
            return 0
        if args.command == "verify-fixtures":
            from .fixture_check import render_table, run_suite
            result = run_suite(args.root)
            if args.as_json:
                print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
            else:
                print(render_table(result))
            return 0 if result["ok"] else 1
        if args.command == 'check' and args.hf_repo and args.data_root is not None:
            raise ValueError("--hf-repo 与 --data-root 不能同时指定")
        if args.command in {'inspect', 'check'} and args.data_root is None and not getattr(args, 'hf_repo', None):
            if args.source == 'converted':
                from .conversion import latest_export
                available = latest_export()
                if not available:
                    raise ValueError('没有可用的已验证转换输出，请先运行 convert')
                args.data_root = Path(available['output_path'])
            else:
                args.data_root = config.default_data_root()
        if args.command in {'convert', 'verify-export'}:
            from .runtime import start_run, wait_run
            request = {'kind': 'conversion', 'input_path': str(args.input.resolve())}
            if args.output_root: request['output_root'] = str(args.output_root.resolve())
            if args.command == 'verify-export':
                request.update(verify_only=True, export_path=str(args.export.resolve()))
            run_id = start_run(request, runs_root=args.runs_root)
            print(f'运行编号：{run_id}', flush=True)
            state = wait_run(run_id, runs_root=args.runs_root, timeout=900)
            print(json.dumps({k: state.get(k) for k in ('run_id', 'status', 'message', 'output_path', 'report_path', 'verification_path')}, ensure_ascii=False, indent=2))
            return 0 if state['status'] == 'completed' else 1
        if args.command == 'fetch-sample' and args.source == 'robomimic' and (args.episodes or args.verify_only):
            raise ValueError("--episodes / --verify-only 仅适用于 SO-100 样本")
        if args.command == 'fetch-hdf5' or (args.command == 'fetch-sample' and args.source == 'robomimic'):
            from .sources import fetch_hdf5
            print(str(fetch_hdf5(args.data_root or DEFAULT_HDF5_ROOT, proxy=args.proxy, progress=print)))
            return 0
        if args.command == "fetch-sample":
            from .source import fetch_sample, verify_manifest, verify_sample
            root = args.data_root or config.default_data_root()
            episodes = parse_episode_range(args.episodes, EPISODES) if args.episodes else None
            if args.verify_upstream and not args.verify_only:
                raise ValueError("--verify-upstream 必须与 --verify-only 一起使用")
            if args.verify_only:
                report = (verify_sample(root, episodes=episodes, proxy=args.proxy,
                                        endpoint=args.endpoint)
                          if args.verify_upstream else verify_manifest(root, episodes=episodes))
                print(json.dumps(report, ensure_ascii=False, indent=2))
                return 0 if report["ok"] else 1
            manifest = fetch_sample(root, proxy=args.proxy, episodes=episodes,
                                    endpoint=args.endpoint,
                                    progress=lambda *parts: print(*parts, flush=True))
            print(json.dumps(manifest, ensure_ascii=False, indent=2))
        elif args.command == "inspect":
            from .dataset import load_episode
            episode = load_episode(args.data_root, args.episode)
            print(json.dumps({
                "episode_index": episode.episode_index,
                "rows": len(episode.table), "expected_length": episode.expected_length,
                "fps": episode.fps, "fields": list(episode.table.columns),
                "state_names": episode.state_names, 'action_names': episode.action_names,
                'source': episode.source, "task": episode.metadata.get("episode", {}),
                "video": str(episode.video_path),
                'video_start_time': episode.video_start_time, 'video_end_time': episode.video_end_time,
                "semantics": "保留来源分量顺序及动作表示；不额外转换坐标或推定单位。",
            }, ensure_ascii=False, indent=2, default=str))
        elif args.command == "make-failure-demo":
            from .demo import create_failure_demo, read_demo_manifest
            target = create_failure_demo(args.data_root or config.default_data_root(), args.target, scenario=args.scenario)
            manifest = read_demo_manifest(target)
            print(json.dumps({"演示目录": str(target), "数据类型": "故障注入测试副本",
                              "说明": manifest["description"], "注入清单": manifest["injections"]},
                             ensure_ascii=False, indent=2))
        elif args.command == "runs":
            from .runtime import list_runs
            print(json.dumps(list_runs(runs_root=args.runs_root), ensure_ascii=False, indent=2, default=str))
        elif args.command == "show-run":
            from .runtime import get_run, read_events
            value = read_events(args.run_id, runs_root=args.runs_root) if args.events else get_run(args.run_id, runs_root=args.runs_root)
            print(json.dumps(value, ensure_ascii=False, indent=2, default=str))
        elif args.command == "merge":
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
        elif args.command == "open":
            import os
            import threading
            import webbrowser
            from .studio.fs import (
                format_ssh_tunnel_hint,
                is_headless_or_ssh,
                is_loopback_host,
                normalize_user_path,
                pick_available_port,
            )
            try:
                import uvicorn
            except ModuleNotFoundError:
                print(
                    '启动 RoboData Studio 网页工作台需要安装可选依赖，请执行：pip install "robodata-workbench[web]"（或 [all]）',
                    file=sys.stderr,
                )
                return 1

            chosen_port, shifted = pick_available_port(args.host, args.port)
            if shifted:
                print(f"提示：端口 {args.port} 已被占用，已自动顺延至 {chosen_port}", flush=True)

            os.environ["ROBODATA_WEB_HOST"] = args.host
            os.environ["ROBODATA_WEB_PORT"] = str(chosen_port)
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
                    os.environ["ROBODATA_STUDIO_OPEN_KIND"] = "local"
                    os.environ["ROBODATA_STUDIO_OPEN_TARGET"] = str(normalize_user_path(args.target))
            else:
                os.environ.pop("ROBODATA_STUDIO_OPEN_KIND", None)
                os.environ.pop("ROBODATA_STUDIO_OPEN_TARGET", None)

            from .config import IS_SOURCE_CHECKOUT, PROJECT_ROOT, ensure_clean_runtime_caches
            cache_cleanup = ensure_clean_runtime_caches()
            if cache_cleanup.get("cleaned"):
                prev_v = cache_cleanup.get("previous_version") or "legacy"
                print(
                    f"检测到版本更新（{prev_v} -> v{APP_VERSION}），已自动清理旧版运行时缓存（exports/ 导出成品已保留）。",
                    flush=True,
                )
            if IS_SOURCE_CHECKOUT:
                dist_html = PROJECT_ROOT / "frontend" / "dist" / "index.html"
                src_dir = PROJECT_ROOT / "frontend" / "src"
                if dist_html.is_file() and src_dir.is_dir():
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

            browser_host = "127.0.0.1" if args.host in {"0.0.0.0", "::", ""} else args.host
            url = f"http://{browser_host}:{chosen_port}"
            headless_ssh = is_headless_or_ssh()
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
            if not args.no_browser and not headless_ssh:
                threading.Timer(0.9, lambda: webbrowser.open(url)).start()
            uvicorn.run("robodata.web:app", host=args.host, port=chosen_port, reload=False)
            return 0
        elif args.command == "check":
            from .runtime import get_run, start_run
            selected_indices = None
            hf_meta = None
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
                selected_indices = hf_meta["episode_indices"]
            elif args.episodes or args.max_episodes is not None:
                if args.max_episodes is not None and args.max_episodes < 1:
                    raise ValueError("--max-episodes 必须大于等于 1")
                from .dataset import load_metadata
                meta = load_metadata(args.data_root.resolve())
                all_indices = list(meta["episode_indices"])
                selected_indices = parse_episode_range(args.episodes, all_indices) if args.episodes else all_indices
                if args.max_episodes is not None:
                    selected_indices = selected_indices[:args.max_episodes]
            output_dir = (args.output or config.default_report_root()).resolve()
            run_request = {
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
            report = json.loads(Path(report_path).read_text(encoding="utf-8")) if report_path and Path(report_path).is_file() else None
            print(json.dumps({"run_id": run_id, "status": state["status"],
                              "summary": report["summary"] if report else None,
                              "report_path": report_path, "artifacts": state.get("artifacts"),
                              "message": state.get("message", "")}, ensure_ascii=False, indent=2, default=str))
            if state["status"] in {"failed", "interrupted"} or report is None:
                return 1
            summary = report["summary"]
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
                print(json.dumps({"ci_format": args.format, "ci_output": str(out_ci_path)},
                                 ensure_ascii=False))
            if summary.get("load_failure_count", 0):
                return 2
            if summary.get("data_issue_count", 0):
                return 3
            if args.fail_on_incomplete and summary.get("not_checked_count", 0):
                return 4
            return 0
        return 0
    except Exception as exc:
        from .adapters import UnsupportedSource
        from .errors import explain_error
        message = str(exc) if isinstance(exc, UnsupportedSource) else explain_error(exc, context="执行命令")
        print(message, file=sys.stderr)
        return 3 if isinstance(exc, UnsupportedSource) else 1


if __name__ == "__main__":
    raise SystemExit(main())
