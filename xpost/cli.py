"""CLI argument parsing and interactive workflow orchestration."""

from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import sys
import time

from . import __version__
from .exporter import export_post
from .fetcher import fetch_logged_in_post, fetch_post, parse_link, read_x_session
from .models import DOWNLOAD_ERRORS, ExportError, GifSettings, Post, error_message
from .ui import ConsoleUI


def build_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser preserving all original options."""
    parser = argparse.ArgumentParser(
        prog="xpost",
        description="将 X 推文、长文章、图片和视频导出为 Markdown，并嵌入 GIF 预览。",
    )
    parser.add_argument("url", nargs="?", help="X 或 Twitter 推文链接；省略时交互输入")
    parser.add_argument(
        "-o",
        "--output-dir",
        type=Path,
        help="导出目录（交互启动时可输入，未指定则使用当前目录）",
    )
    parser.add_argument("--timeout", type=int, default=20, help="单次网络操作超时（秒，默认 20）")
    parser.add_argument("--gif-fps", type=int, default=10, help="GIF 每秒帧数（1–30，默认 10）")
    parser.add_argument("--gif-max-edge", type=int, default=480, help="GIF 最大边长（64–1920 像素，默认 480）")
    parser.add_argument(
        "--gif-seconds",
        type=int,
        help="只转换视频开头指定秒数；默认转换整段，原视频始终保留",
    )
    parser.add_argument("--no-banner", action="store_true", help="交互启动时不显示欢迎卡片")
    parser.add_argument("--login", action="store_true", help="隐藏输入本次使用的 X Cookie（默认不登录）")
    parser.add_argument("-V", "--version", action="version", version=f"xpost {__version__}")
    return parser


def prepare_output_dir(output_dir: Path | None, prompt_for_dir: bool, ui: ConsoleUI) -> Path:
    """Resolve and create the target output directory, prompting interactively if needed."""
    if output_dir is None and prompt_for_dir:
        folder = ui.prompt_output_dir(Path.cwd()).strip()
        if len(folder) >= 2 and folder[0] == folder[-1] and folder[0] in ('"', "'"):
            folder = folder[1:-1]
        if folder:
            output_dir = Path(folder)
    try:
        directory = (output_dir or Path.cwd()).expanduser().resolve()
        directory.mkdir(parents=True, exist_ok=True)
    except (OSError, RuntimeError, ValueError) as exc:
        label = str(output_dir) if output_dir is not None else "当前目录"
        raise ExportError(f"无法使用导出目录「{label}」：{exc}") from exc
    return directory


def _post_brief(post: Post) -> str:
    """Build a compact one-line summary of the fetched post for progress output."""
    parts = [f"@{post.handle}" if post.handle else f"ID {post.id}"]
    if post.article:
        parts.append("含长文章")
    if post.photos:
        parts.append(f"{len(post.photos)} 张图片")
    if post.motions:
        parts.append(f"{len(post.motions)} 个视频/动图")
    if not (post.article or post.photos or post.motions):
        parts.append("纯文字推文")
    return " · ".join(parts)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.timeout <= 0 or (args.gif_seconds is not None and args.gif_seconds <= 0):
        parser.error("--timeout 和 --gif-seconds 必须大于 0。")
    if not (1 <= args.gif_fps <= 30 and 64 <= args.gif_max_edge <= 1920):
        parser.error("--gif-fps 须为 1–30，--gif-max-edge 须为 64–1920。")

    settings = GifSettings(args.gif_fps, args.gif_max_edge, args.gif_seconds)
    ui = ConsoleUI()
    has_ffmpeg = bool(shutil.which("ffmpeg"))

    try:
        link = args.url
        interactive_launch = link is None and ui.interactive
        if interactive_launch and not args.no_banner:
            ui.show_banner(
                login_mode=args.login,
                output_dir=args.output_dir,
                settings=settings,
                has_ffmpeg=has_ffmpeg,
            )

        if link is None:
            link = ui.prompt_link()
        post_id, url = parse_link(link)

        prompt_for_dir = args.url is None and ui.interactive
        output_dir = prepare_output_dir(args.output_dir, prompt_for_dir, ui)

        session: tuple[str, str] | None = None
        if args.login:
            session = read_x_session(ui.cookie_prompt_str())
            if ui.interactive:
                sys.stdout.write("\n")
                sys.stdout.flush()

        started = time.perf_counter()

        # Step 1: Fetch post data
        fetch_msg = "正在通过登录态接口获取推文数据..." if args.login else "正在连接 X 并解析推文内容..."
        with ui.status(fetch_msg) as spin:
            if args.login:
                assert session is not None
                post = fetch_logged_in_post(post_id, args.timeout, *session)
            else:
                post = fetch_post(url, post_id, args.timeout)
            spin.succeed(f"已解析推文  {_post_brief(post)}")

        # Step 2: Export Markdown & media
        with ui.status("正在导出正文与媒体附件...") as spin:
            md, counts = export_post(
                post,
                output_dir,
                args.timeout,
                settings,
                on_progress=spin.update,
                on_warning=spin.log_warning,
            )
            if counts.failures:
                spin.warn(f"导出完成（{counts.failures} 个媒体项失败）")
            else:
                spin.succeed("正文与媒体已全部导出")

        elapsed = time.perf_counter() - started
    except (KeyboardInterrupt, EOFError):
        ui.show_cancelled()
        return 130
    except DOWNLOAD_ERRORS as exc:
        msg = error_message(exc)
        hint = None
        if "不可公开访问" in msg or "HTTP 401" in msg or "HTTP 403" in msg:
            hint = "提示：若该推文需要登录查看，可附加 --login 参数重试。"
        ui.show_error(msg, hint=hint)
        return 1

    ui.show_summary(md, post, counts, elapsed)
    return 2 if counts.failures else 0
