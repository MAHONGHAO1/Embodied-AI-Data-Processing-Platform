"""Console entry points; use the same readers and checks as the web application."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from .cli_handlers import COMMAND_HANDLERS
from .config import APP_VERSION, RULE_VERSION
from .sources import DEFAULT_HDF5_ROOT, HDF5_PATH


def _add_quality_and_data_parsers(sub: argparse._SubParsersAction) -> None:
    fetch = sub.add_parser("fetch-sample", help="获取固定版本的公开任务（默认 5 条）")
    fetch.add_argument("--source", choices=("so100", "robomimic"), default="so100")
    fetch.add_argument("--data-root", type=Path, default=None)
    fetch.add_argument(
        "--episodes", default=None, help="SO-100 episode 范围，如 0-1；缺省用 ROBODATA_SO100_EPISODES 或 0-4"
    )
    fetch.add_argument("--verify-only", action="store_true", help="只校验本地样本与来源清单，不下载")
    fetch.add_argument(
        "--verify-upstream", action="store_true", help="配合 --verify-only，联网复核固定 revision 的上游文件标识"
    )
    fetch.add_argument("--proxy", default=None, help="可选进程级 HTTP(S) 代理；不保存、不修改系统配置")
    fetch.add_argument(
        "--endpoint",
        default=None,
        help="下载传输端点，默认 huggingface.co；镜像只改变传输路径，revision 与哈希校验不变",
    )

    hdf = sub.add_parser("fetch-hdf5", help="获取固定版本 robomimic 仿真 HDF5 测试样本")
    hdf.add_argument("--data-root", type=Path, default=DEFAULT_HDF5_ROOT)
    hdf.add_argument("--proxy", default=None)

    inspect_p = sub.add_parser("inspect", help="读取一条任务，打印字段与样本统计")
    inspect_p.add_argument("--source", choices=("so100", "converted"), default="so100")
    inspect_p.add_argument("--data-root", type=Path, default=None)
    inspect_p.add_argument("--episode", type=int, default=0)

    check = sub.add_parser("check", help="校验本地全格式（LeRobot v2/v3、HDF5、MCAP、ROS1 bag、RLDS）或 HuggingFace 数据集并输出质检报告")
    check.add_argument("--source", choices=("so100", "converted"), default="so100")
    check.add_argument("--data-root", type=Path, default=None, help="本地数据集路径（支持 LeRobot 目录、.hdf5/.h5、.mcap、.bag 或 RLDS 目录）")
    check.add_argument("--hf-repo", default=None, help="直接拉取并校验 HuggingFace 数据集（如 lerobot/pusht）")
    check.add_argument("--hf-revision", default="main", help="配合 --hf-repo 指定分支、tag 或固定 commit SHA（默认 main）")
    check.add_argument("--cache-dir", type=Path, default=None, help="配合 --hf-repo 指定本地缓存根目录（默认 ~/.cache/robodata/hf）")
    check.add_argument("--endpoint", default="https://huggingface.co", help="配合 --hf-repo 指定 HuggingFace 传输端点或镜像")
    check.add_argument("--proxy", default=None, help="配合 --hf-repo 指定进程级 HTTP(S) 代理")
    check.add_argument("--episodes", default=None, help="仅检查指定 Episode 范围（如 0-4 或 0,2,5）")
    check.add_argument("--max-episodes", type=int, default=None, help="仅检查前 N 条 Episode（快速抽检大数据集）")
    check.add_argument("--max-step-delta", type=float, default=None, help="可选物理单帧跳变绝对上限（默认 0 表示仅启用自适应单帧毛刺检测）")
    check.add_argument("--output", type=Path, default=None)
    check.add_argument("--skip-video", action="store_true", help="跳过视频检查；报告明确标为未检查")
    check.add_argument("--node-timeout", type=float, default=60, help="普通节点超时秒数")
    check.add_argument("--video-timeout", type=float, default=120, help="视频解码节点超时秒数")
    check.add_argument("--execution-demo", choices=("none", "video_timeout"), default="none", help="video_timeout：明确标注的人为运行等待演示")
    check.add_argument("--runs-root", type=Path, default=None, help="可选运行记录目录")
    check.add_argument("--format", choices=("json", "junit", "sarif"), default="json", help="额外输出给 CI 的文件：junit 测试面板用，sarif 扫描视图用")
    check.add_argument("--emit-contract", type=Path, default=None, help="把验收结论写进指定目录（QUALITY_REPORT.json/.md），随交付包一起走")
    check.add_argument("--fail-on-incomplete", action="store_true", help="有未执行的判据时也返回非 0（用于把不完整的检查当失败）")


def _add_ops_and_studio_parsers(sub: argparse._SubParsersAction) -> None:
    for name in ("convert", "verify-export"):
        conv = sub.add_parser(name, help="HDF5 官方转换" if name == "convert" else "独立离线官方加载验证")
        conv.add_argument("--input", type=Path, default=HDF5_PATH)
        conv.add_argument("--output-root", type=Path, default=None)
        conv.add_argument("--runs-root", type=Path, default=None)
        if name == "verify-export":
            conv.add_argument("--export", type=Path, required=True)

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
    demo.add_argument(
        "--scenario", choices=("anomalies", "missing_video"), default="anomalies", help="anomalies：数据异常；missing_video：单任务视频缺失"
    )

    adapters = sub.add_parser("adapters", help="列出、探测或预检数据源适配器")
    adapters_sub = adapters.add_subparsers(dest="adapters_command", required=True)
    adapters_sub.add_parser("list", help="列出已注册适配器与声明支持的版本")
    for action, help_text in (("detect", "探测一个本地输入匹配哪个适配器"), ("inspect", "输出匹配适配器的结构预检摘要")):
        cmd = adapters_sub.add_parser(action, help=help_text)
        cmd.add_argument("--input", type=Path, required=True)
        cmd.add_argument("--test-label", default=None, help="仅用于明确标注的故障副本")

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
    open_cmd.add_argument("target", nargs="?", default=None, help="可选本地 LeRobot 数据目录路径（或传入 demo 秒开内置坏片演示集）")
    open_cmd.add_argument("--hf-repo", default=None, help="直接拉取并打开 HuggingFace 数据集（如 lerobot/aloha_static_coffee）")
    open_cmd.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1）")
    open_cmd.add_argument("--port", type=int, default=8765, help="监听端口（默认 8765，占用时自动顺延）")
    open_cmd.add_argument("--no-browser", action="store_true", help="仅启动服务，不自动弹出浏览器")
    open_cmd.add_argument(
        "--app",
        action="store_true",
        help="以无地址栏独立桌面应用窗口打开（支持单实例复用与关闭窗口 15 秒自动干净退出）",
    )
    open_cmd.add_argument(
        "--detach",
        action="store_true",
        help="脱离当前控制台窗口在后台无黑框运行（供桌面快捷启动器使用）",
    )
    open_cmd.add_argument(
        "--notify-error",
        action="store_true",
        help="无控制台模式下若启动异常则记录日志并弹出系统提示框",
    )
    open_cmd.add_argument(
        "--allow-remote-browse",
        action="store_true",
        help="配合 --host 0.0.0.0 显式允许局域网目录浏览（仅建议可信内网使用；公网/远程推荐 ssh -L）",
    )

    shortcut_cmd = sub.add_parser("desktop-shortcut", help="在桌面生成免敲命令一键启动图标（Windows/macOS/Linux）")
    shortcut_cmd.add_argument("--target-dir", "--dir", dest="target_dir", type=Path, default=None, help="可选输出目录（默认写入系统桌面）")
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
    merge_cmd.add_argument("--camera-remap", action="append", default=[], help="源集相机名映射，格式 src_idx:old_cam=new_cam（可重复传参）")
    merge_cmd.add_argument("--task-override", action="append", default=[], help="按源集覆写任务指令，格式 src_idx=任务描述（可重复传参）")
    merge_cmd.add_argument("--min-frames", type=int, default=1, help="最短轨迹帧数保护（默认 1，设为 16 可防 ACT/Diffusion chunk 崩溃）")
    merge_cmd.add_argument("--skip-short", action="store_true", help="自动跳过短于 --min-frames 的轨迹而非报错")
    merge_cmd.add_argument("--val-ratio", type=float, default=0.0, help="验证集切分比例 [0.0, 0.5)，如 0.1")
    merge_cmd.add_argument("--target-width", type=int, default=None, help="reencode_h264 模式下统一输出宽度（像素）")
    merge_cmd.add_argument("--target-height", type=int, default=None, help="reencode_h264 模式下统一输出高度（像素）")
    merge_cmd.add_argument("--probe-only", action="store_true", help="仅执行兼容预检，不写出合并文件")

    sub.add_parser("mcp", help="启动官方 MCP Server（stdio），供 Claude Desktop / Cursor / Antigravity 等 AI Agent 直接调用")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="robodata",
        description="RoboData — Pre-delivery quality gate, LeRobot converter, and local workbench",
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"robodata {APP_VERSION} (rules {RULE_VERSION})",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    _add_quality_and_data_parsers(sub)
    _add_ops_and_studio_parsers(sub)
    return parser


def main(argv=None):
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    notify_on_crash = "--notify-error" in raw_argv
    if sys.stdout is None or sys.stderr is None:
        from .studio.desktop_window import ensure_gui_stdio_streams

        ensure_gui_stdio_streams()
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = int(exc.code) if isinstance(exc.code, int) else (0 if exc.code is None else 1)
        if notify_on_crash and code != 0:
            from .studio.desktop_window import notify_desktop_launch_error

            notify_desktop_launch_error(f"命令行启动参数无效（退出码 {code}）：{' '.join(raw_argv)}")
        raise
    try:
        handler = COMMAND_HANDLERS.get(args.command)
        return handler(args) if handler is not None else 0
    except SystemExit as exc:
        code = int(exc.code) if isinstance(exc.code, int) else (0 if exc.code is None else 1)
        if getattr(args, "notify_error", False) and code != 0:
            from .studio.desktop_window import notify_desktop_launch_error

            notify_desktop_launch_error(f"后台服务异常退出（退出码 {code}）")
        return code
    except Exception as exc:
        from .adapters import UnsupportedSource
        from .errors import explain_error

        message = str(exc) if isinstance(exc, UnsupportedSource) else explain_error(exc, context="执行命令")
        print(message, file=sys.stderr)
        if getattr(args, "notify_error", False):
            from .studio.desktop_window import notify_desktop_launch_error

            notify_desktop_launch_error(message)
        return 3 if isinstance(exc, UnsupportedSource) else 1


if __name__ == "__main__":
    raise SystemExit(main())
