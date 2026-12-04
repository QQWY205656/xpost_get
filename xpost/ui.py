"""Modern TrueColor terminal UI for XPost (zero external dependencies)."""

from __future__ import annotations

from contextlib import contextmanager
import ctypes
from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
import sys
import threading
import time
from typing import Iterator
from unicodedata import combining, east_asian_width

from . import __version__
from .models import ExportCounts, GifSettings, Post

ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
SPINNER_FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")
ASCII_SPINNER_FRAMES = ("-", "\\", "|", "/")

X_LOGO = (
    "╲ ╲  ╱",
    " ╲ ╲╱ ",
    " ╱╲ ╲ ",
    "╱  ╲ ╲",
)
X_LOGO_GRADIENT = (
    "1;38;2;232;69;50",    # Vermilion     #E84532 (正朱红)
    "1;38;2;238;104;78",   # Light Cinnabar #EE684E (浅朱红)
    "1;38;2;243;166;142",  # Warm Coral    #F3A68E (绯米过渡)
    "1;38;2;245;239;230",  # Rice White    #F5EFE6 (温润米白)
)


@dataclass(frozen=True)
class Theme:
    """Vermilion (朱红) & Warm Rice White (米白) TrueColor ANSI palette."""

    border: str = "38;2;118;104;96"         # Warm Stone Gray (暖墨灰)
    divider: str = "38;2;82;72;66"          # Deep Warm Charcoal
    title: str = "1;38;2;247;242;232"       # Warm Rice White bold (米白)
    text: str = "38;2;232;222;208"          # Soft Ivory Cream (浅米白)
    muted: str = "38;2;162;148;136"         # Warm Ash Beige (暖灰)
    accent: str = "1;38;2;232;69;50"        # Vermilion bold (朱红)
    accent_soft: str = "38;2;242;122;98"    # Soft Vermilion (浅朱砂)
    indigo: str = "1;38;2;238;104;78"       # Warm Cinnabar
    pill: str = "1;38;2;248;243;234;48;2;156;38;28"  # 米白字 + 朱红印章底
    pill_warn: str = "1;38;2;247;242;232;48;2;130;86;28"
    success: str = "1;38;2;126;203;161"     # Soft Celadon Jade (温润玉青)
    success_border: str = "38;2;92;148;118"
    warn: str = "1;38;2;242;186;92"         # Warm Amber Gold (琥珀金)
    warn_border: str = "38;2;184;138;68"
    error: str = "1;38;2;244;88;74"         # Bright Vermilion Red (赤红)
    error_border: str = "38;2;192;64;54"


def enable_windows_vt_mode() -> bool:
    """Enable ANSI Virtual Terminal Processing on Windows console handles."""
    if os.name != "nt":
        return True
    try:
        kernel32 = ctypes.windll.kernel32
        enabled = False
        for handle_id in (-11, -12):  # STD_OUTPUT_HANDLE, STD_ERROR_HANDLE
            handle = kernel32.GetStdHandle(handle_id)
            if not handle or handle == -1:
                continue
            mode = ctypes.c_uint32()
            if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                if mode.value & 0x0004:
                    enabled = True
                elif kernel32.SetConsoleMode(handle, mode.value | 0x0004):
                    enabled = True
        return enabled
    except Exception:
        return False


def display_width(text: str) -> int:
    """Calculate terminal column width of a string (ignoring ANSI escapes)."""
    clean = ANSI_RE.sub("", text)
    width = 0
    for ch in clean:
        if combining(ch):
            continue
        width += 2 if east_asian_width(ch) in {"W", "F"} else 1
    return width


def truncate_middle(text: str, max_width: int) -> str:
    """Truncate a long string (such as a file path) from the middle to fit max_width."""
    if max_width <= 3 or display_width(text) <= max_width:
        return text
    ellipsis = "..."
    budget = max_width - len(ellipsis)
    left_budget = budget // 2
    right_budget = budget - left_budget

    left_chars: list[str] = []
    acc = 0
    for ch in text:
        w = 0 if combining(ch) else (2 if east_asian_width(ch) in {"W", "F"} else 1)
        if acc + w > left_budget:
            break
        left_chars.append(ch)
        acc += w

    right_chars: list[str] = []
    acc = 0
    for ch in reversed(text):
        w = 0 if combining(ch) else (2 if east_asian_width(ch) in {"W", "F"} else 1)
        if acc + w > right_budget:
            break
        right_chars.append(ch)
        acc += w

    return "".join(left_chars) + ellipsis + "".join(reversed(right_chars))


def wrap_text(text: str, max_width: int) -> list[str]:
    """Wrap mixed CJK/ASCII text cleanly so every line fits within max_width columns."""
    if max_width <= 4:
        return [text]
    lines: list[str] = []
    for raw_line in text.splitlines() or [""]:
        if not raw_line:
            lines.append("")
            continue
        current: list[str] = []
        width = 0
        for ch in raw_line:
            w = 0 if combining(ch) else (2 if east_asian_width(ch) in {"W", "F"} else 1)
            if width + w > max_width and current:
                lines.append("".join(current))
                current = []
                width = 0
                if ch == " ":
                    continue
            current.append(ch)
            width += w
        if current:
            lines.append("".join(current))
    return lines or [""]


class SpinnerHandle:
    """Live animated spinner controller returned by `ConsoleUI.status(...)`."""

    def __init__(self, ui: "ConsoleUI", message: str):
        self._ui = ui
        self._message = message
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._finished = False
        self._last_width = 0

    def start(self) -> None:
        if not self._ui.interactive_stdout:
            self._ui._write(f"  * {self._message}\n")
            return
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _render_frame(self, frame: str) -> None:
        max_msg = max(12, self._ui.columns - 8)
        msg = truncate_middle(self._message, max_msg)
        line = f"  {self._ui.style(frame, self._ui.theme.accent)}  {self._ui.style(msg, self._ui.theme.text)}"
        w = display_width(line)
        pad = max(0, self._last_width - w)
        self._last_width = w
        self._ui._write("\r" + line + " " * pad)

    def _clear_line(self) -> None:
        if self._ui.interactive_stdout and self._last_width > 0:
            self._ui._write("\r" + " " * self._last_width + "\r")
            self._last_width = 0

    def _run(self) -> None:
        frames = SPINNER_FRAMES if self._ui.unicode_ui else ASCII_SPINNER_FRAMES
        idx = 0
        while not self._stop.is_set():
            with self._lock:
                if self._finished:
                    return
                self._render_frame(frames[idx % len(frames)])
            idx += 1
            self._stop.wait(0.08)

    def update(self, message: str) -> None:
        with self._lock:
            self._message = message
            if not self._ui.interactive_stdout:
                self._ui._write(f"  * {message}\n")

    def log_warning(self, message: str) -> None:
        """Print a warning cleanly above the active spinner without mangling output."""
        with self._lock:
            self._clear_line()
            icon = "!" if not self._ui.unicode_ui else "!"
            badge = self._ui.style(icon, self._ui.theme.warn)
            self._ui._write(
                f"  {badge}  {self._ui.style(message, self._ui.theme.warn)}\n",
                stream=sys.stderr,
            )

    def _finish(self, icon: str, icon_style: str, message: str, text_style: str) -> None:
        with self._lock:
            if self._finished:
                return
            self._finished = True
            self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=0.5)
        self._clear_line()
        self._ui._write(
            f"  {self._ui.style(icon, icon_style)}  {self._ui.style(message, text_style)}\n"
        )

    def succeed(self, message: str | None = None) -> None:
        icon = "✓" if self._ui.unicode_ui else "OK"
        self._finish(icon, self._ui.theme.success, message or self._message, self._ui.theme.text)

    def warn(self, message: str | None = None) -> None:
        self._finish("!", self._ui.theme.warn, message or self._message, self._ui.theme.warn)

    def fail(self, message: str | None = None) -> None:
        icon = "✗" if self._ui.unicode_ui else "ERR"
        self._finish(icon, self._ui.theme.error, message or self._message, self._ui.theme.error)


class ConsoleUI:
    """Cohesive, responsive CLI renderer with TrueColor and graceful fallbacks."""

    def __init__(self, force_color: bool | None = None):
        self.theme = Theme()
        self.interactive_stdin = bool(sys.stdin.isatty())
        self.interactive_stdout = bool(sys.stdout.isatty())
        self.interactive = self.interactive_stdin and self.interactive_stdout
        self.term = os.environ.get("TERM", "").lower()

        vt_ready = enable_windows_vt_mode() if self.interactive_stdout else False
        if force_color is not None:
            self.color = force_color
        else:
            env_color = (
                "NO_COLOR" not in os.environ
                and self.term != "dumb"
                and (
                    os.name != "nt"
                    or vt_ready
                    or "WT_SESSION" in os.environ
                    or os.environ.get("TERM_PROGRAM") in {"vscode", "WezTerm"}
                    or "ANSICON" in os.environ
                )
            )
            self.color = self.interactive_stdout and env_color

        encoding = sys.stdout.encoding or "utf-8"
        try:
            "X推文归档".encode(encoding)
            self.cjk_ok = True
        except UnicodeEncodeError:
            self.cjk_ok = False
        try:
            "╭─╮│╰╯└╲╱◆●○✦✓✗❯·⠋".encode(encoding)
            self.unicode_ui = self.term != "dumb"
        except UnicodeEncodeError:
            self.unicode_ui = False

    @property
    def columns(self) -> int:
        return shutil.get_terminal_size(fallback=(84, 24)).columns

    def style(self, text: str, ansi: str) -> str:
        return f"\x1b[{ansi}m{text}\x1b[0m" if self.color and ansi else text

    def _write(self, text: str, stream=None) -> None:
        out = stream or sys.stdout
        out.write(text)
        out.flush()

    def _card_box(
        self,
        title_left: str,
        title_right: str,
        body_lines: list[str],
        border_ansi: str,
        title_ansi: str,
        right_ansi: str = "",
        inner_width: int = 62,
        stream=None,
    ) -> None:
        indent = "  "
        if not self.unicode_ui:
            top = f"{indent}+- {title_left} " + "-" * max(2, inner_width - display_width(title_left) - display_width(title_right) - 5) + (f" {title_right} -+" if title_right else "-+")
            self._write("\n" + top + "\n", stream=stream)
            for line in body_lines:
                self._write(f"{indent}| {line}\n", stream=stream)
            self._write(indent + "+" + "-" * (inner_width + 2) + "+\n", stream=stream)
            return

        left_seg = f"─ {self.style(title_left, title_ansi)} " if title_left else ""
        right_seg = f" {self.style(title_right, right_ansi or self.theme.muted)} ─" if title_right else ""
        left_w = display_width(left_seg)
        right_w = display_width(right_seg)
        fill = max(1, inner_width - left_w - right_w)

        top = (
            indent
            + self.style("╭", border_ansi)
            + (self.style("─ ", border_ansi) + self.style(title_left, title_ansi) + " " if title_left else "")
            + self.style("─" * fill, border_ansi)
            + (" " + self.style(title_right, right_ansi or self.theme.muted) + self.style(" ─", border_ansi) if title_right else "")
            + self.style("╮", border_ansi)
        )
        bottom = indent + self.style("╰" + "─" * inner_width + "╯", border_ansi)

        rendered = [top]
        bar = self.style("│", border_ansi)
        for line in body_lines:
            pad = max(0, inner_width - display_width(line))
            rendered.append(f"{indent}{bar}{line}{' ' * pad}{bar}")
        rendered.append(bottom)
        self._write("\n".join(rendered) + "\n", stream=stream)

    def show_banner(
        self,
        login_mode: bool,
        output_dir: Path | None,
        settings: GifSettings,
        has_ffmpeg: bool,
    ) -> None:
        """Render the modern launch dashboard card."""
        if not self.cjk_ok:
            self._write(f"\n  XPOST ARCHIVE v{__version__}\n\n")
            return

        cols = self.columns
        if cols < 68 or not self.unicode_ui:
            # Compact header for narrow terminals
            title = self.style("✦ XPOST", self.theme.accent)
            ver = self.style(f"v{__version__}", self.theme.muted)
            sub = self.style("X 推文与长文归档工具 · Markdown", self.theme.text)
            self._write(f"\n  {title}  {ver}\n  {sub}\n\n")
            return

        inner_width = min(66, cols - 6)
        right_width = inner_width - 17  # 12 (logo area) + 1 (divider) + 2 (pad) + 2 (right margin)

        mode_label = (
            self.style("● 登录态会话", self.theme.warn)
            if login_mode
            else self.style("● 公开免登录", self.theme.accent_soft)
        )
        ffmpeg_label = (
            self.style("● 已就绪", self.theme.success)
            if has_ffmpeg
            else self.style("○ 未检测到", self.theme.warn)
        )

        # Row 1: Title + frosted Markdown pill right-aligned
        app_title = self.style("X 推文与长文归档器", self.theme.title)
        pill = self.style(" Markdown ", self.theme.pill)
        gap1 = max(2, right_width - display_width(app_title) - display_width(pill))
        info_row_1 = app_title + (" " * gap1) + pill

        # Row 2: Capabilities with subtle dot separators
        dot = self.style(" · ", self.theme.muted)
        caps = dot.join(
            self.style(part, self.theme.text)
            for part in ("推文正文", "长文章", "原图", "MP4", "GIF 预览")
        )
        info_row_2 = caps

        # Row 3: Mode & FFmpeg status
        mode_part = f"{self.style('模式', self.theme.muted)} {mode_label}"
        ff_part = f"{self.style('FFmpeg', self.theme.muted)} {ffmpeg_label}"
        gap3 = max(3, right_width - display_width(mode_part) - display_width(ff_part))
        # Keep FFmpeg neatly aligned without stretching too far apart
        info_row_3 = mode_part + (" " * min(gap3, 6)) + ff_part

        # Row 4: Working/output directory + GIF spec
        target_dir = str((output_dir or Path.cwd()).expanduser())
        gif_spec = f"{settings.fps}fps·{settings.max_edge}px"
        dir_prefix = self.style("目录", self.theme.muted) + " "
        spec_rendered = self.style(gif_spec, self.theme.muted)
        dir_budget = max(14, right_width - display_width(dir_prefix) - display_width(spec_rendered) - 2)
        dir_display = self.style(truncate_middle(target_dir, dir_budget), self.theme.text)
        gap4 = max(2, right_width - display_width(dir_prefix) - display_width(dir_display) - display_width(spec_rendered))
        info_row_4 = dir_prefix + dir_display + (" " * gap4) + spec_rendered

        info_rows = (info_row_1, info_row_2, info_row_3, info_row_4)
        sep = self.style("│", self.theme.divider)

        body = [""]
        for logo_line, grad, info in zip(X_LOGO, X_LOGO_GRADIENT, info_rows):
            styled_logo = self.style(logo_line, grad)
            body.append(f"   {styled_logo}   {sep}  {info}")
        body.append("")

        top_right = f"LOGIN · v{__version__}" if login_mode else f"v{__version__}"
        right_style = self.theme.warn if login_mode else self.theme.muted

        self._write("\n")
        self._card_box(
            title_left="✦ XPOST",
            title_right=top_right,
            body_lines=body,
            border_ansi=self.theme.border,
            title_ansi=self.theme.accent,
            right_ansi=right_style,
            inner_width=inner_width,
        )
        self._write("\n")

    def _prompt_header(self, title: str, hint: str, accent: str | None = None) -> str:
        color = accent or self.theme.accent
        if not self.unicode_ui:
            self._write(f"  * {title}\n    {hint}\n")
            return "  > "
        diamond = self.style("◆", color)
        rail = self.style("│", self.theme.divider)
        corner = self.style("└─", self.theme.divider)
        chevron = self.style("❯", color)
        self._write(
            f"  {diamond}  {self.style(title, self.theme.title)}\n"
            f"  {rail}  {self.style(hint, self.theme.muted)}\n"
        )
        return f"  {corner} {chevron} "

    def prompt_link(self) -> str:
        """Render the guided link input prompt and return the user's raw input."""
        if not self.interactive:
            return input("请输入 X 推文链接：")
        prompt = self._prompt_header(
            "推文链接",
            "粘贴 x.com / twitter.com 单条推文链接，按 Enter 继续（Ctrl+C 退出）",
        )
        value = input(prompt)
        self._write("\n")
        return value

    def prompt_output_dir(self, default_dir: Path) -> str:
        """Render the guided output directory prompt and return the user's raw input."""
        if not self.interactive:
            return input("  导出目录（直接回车使用当前目录）：")
        hint = f"直接回车保存到 {truncate_middle(str(default_dir), 36)}，支持拖入文件夹"
        prompt = self._prompt_header("导出目录", hint)
        value = input(prompt)
        self._write("\n")
        return value

    def cookie_prompt_str(self) -> str:
        """Render the guided Cookie header and return the prompt string for getpass()."""
        if not self.interactive:
            return "  粘贴自己的 X Cookie（输入不显示，仅本次使用）："
        return self._prompt_header(
            "登录态 Cookie",
            "粘贴包含 auth_token 与 ct0 的 Cookie（输入隐藏，仅本次内存使用）",
            accent=self.theme.warn,
        )

    @contextmanager
    def status(self, message: str) -> Iterator[SpinnerHandle]:
        """Context manager displaying a live spinner during long-running steps."""
        handle = SpinnerHandle(self, message)
        handle.start()
        try:
            yield handle
        finally:
            if not handle._finished:
                handle._stop.set()
                if handle._thread is not None:
                    handle._thread.join(timeout=0.5)
                handle._clear_line()

    def show_summary(
        self,
        md_path: Path,
        post: Post,
        counts: ExportCounts,
        elapsed: float,
    ) -> None:
        """Render the final export summary card (or concise plain text if redirected)."""
        if not self.interactive_stdout:
            self._write(f"已写入：{md_path}\n")
            self._write(
                f"已保存 {counts.photos} 张静态图片、{counts.originals} 个原始动图/视频；"
                f"已嵌入 {counts.gifs} 个 GIF。\n"
            )
            if counts.failures:
                self._write(
                    f"有 {counts.failures} 个媒体下载或转换失败，已保留正文和成功下载的文件。\n",
                    stream=sys.stderr,
                )
            return

        inner_width = min(66, max(44, self.columns - 6))
        val_width = inner_width - 10  # "  标签  " = 8 cols + 2 right margin

        author = f"@{post.handle}" if post.handle else f"ID:{post.author_id}"
        pub = post.published.strftime("%Y-%m-%d %H:%M")
        dot = self.style(" · ", self.theme.muted)

        # Build stats line
        stat_parts = [
            f"{counts.photos} 张图片",
            f"{counts.originals} 个原始视频/动图",
            f"{counts.gifs} 个 GIF 预览",
        ]
        if post.article:
            stat_parts.insert(0, "含长文章")
        stats_text = dot.join(self.style(p, self.theme.text) for p in stat_parts)

        body: list[str] = [""]

        # Path row (multi-line wrap so full path is always readable & copyable)
        path_lines = wrap_text(str(md_path), val_width)
        for idx, pline in enumerate(path_lines):
            label = self.style("文件", self.theme.muted) if idx == 0 else "    "
            body.append(f"  {label}  {self.style(pline, self.theme.title)}")

        # Author & metadata row
        meta = (
            self.style(author, self.theme.accent_soft)
            + dot
            + self.style(f"ID {post.id}", self.theme.text)
            + dot
            + self.style(pub, self.theme.muted)
        )
        body.append(f"  {self.style('推文', self.theme.muted)}  {meta}")

        # Stats row
        if display_width(stats_text) <= val_width:
            body.append(f"  {self.style('统计', self.theme.muted)}  {stats_text}")
        else:
            plain_stats = " · ".join(stat_parts)
            for idx, sline in enumerate(wrap_text(plain_stats, val_width)):
                label = self.style("统计", self.theme.muted) if idx == 0 else "    "
                body.append(f"  {label}  {self.style(sline, self.theme.text)}")

        if counts.failures:
            warn_msg = f"{counts.failures} 个媒体下载或转换失败，已保留正文与成功文件"
            for idx, wline in enumerate(wrap_text(warn_msg, val_width)):
                label = self.style("提示", self.theme.warn) if idx == 0 else "    "
                body.append(f"  {label}  {self.style(wline, self.theme.warn)}")

        body.append("")

        partial = counts.failures > 0
        title_left = "! 部分完成" if partial else ("✓ 导出完成" if self.unicode_ui else "OK 导出完成")
        border_ansi = self.theme.warn_border if partial else self.theme.success_border
        title_ansi = self.theme.warn if partial else self.theme.success

        self._write("\n")
        self._card_box(
            title_left=title_left,
            title_right=f"{elapsed:.1f}s",
            body_lines=body,
            border_ansi=border_ansi,
            title_ansi=title_ansi,
            right_ansi=self.theme.muted,
            inner_width=inner_width,
        )
        self._write("\n")

    def show_error(self, message: str, hint: str | None = None) -> None:
        """Render a clear styled error box on stderr."""
        if not self.interactive_stdout:
            self._write(f"导出失败：{message}\n", stream=sys.stderr)
            return

        inner_width = min(66, max(44, self.columns - 6))
        text_width = inner_width - 4
        body = [""]
        for line in wrap_text(message, text_width):
            body.append(f"  {self.style(line, self.theme.text)}")
        if hint:
            body.append("")
            for line in wrap_text(hint, text_width):
                body.append(f"  {self.style(line, self.theme.muted)}")
        body.append("")

        title = "✗ 导出失败" if self.unicode_ui else "ERR 导出失败"
        self._write("\n", stream=sys.stderr)
        self._card_box(
            title_left=title,
            title_right="",
            body_lines=body,
            border_ansi=self.theme.error_border,
            title_ansi=self.theme.error,
            inner_width=inner_width,
            stream=sys.stderr,
        )
        self._write("\n", stream=sys.stderr)

    def show_cancelled(self) -> None:
        """Render a gentle cancellation notice."""
        if not self.interactive_stdout:
            self._write("\n已取消。\n", stream=sys.stderr)
            return
        icon = "○" if self.unicode_ui else "-"
        self._write(
            f"\n  {self.style(icon, self.theme.muted)}  {self.style('已取消本次操作。', self.theme.muted)}\n\n",
            stream=sys.stderr,
        )
