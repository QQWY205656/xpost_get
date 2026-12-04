"""Markdown rendering and atomic file export for X posts and articles."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
import re
import shutil
import sys
from tempfile import NamedTemporaryFile

from .fetcher import motion_source
from .media import download_motion, fetch_photo, make_gif, mp4_details
from .models import (
    Article,
    DOWNLOAD_ERRORS,
    ExportCounts,
    ExportError,
    GifSettings,
    Motion,
    Post,
    error_message,
    lookup,
)


def atomic_write(path: Path, data: bytes) -> None:
    """Write bytes atomically via a temporary file in the target directory."""
    temp = None
    try:
        with NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as f:
            temp = Path(f.name)
            f.write(data)
        temp.replace(path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def literal_block(text: str) -> list[str]:
    """Wrap untrusted user text inside a safely sized Markdown code fence."""
    fence = "`" * max(3, max(map(len, re.findall(r"`+", text)), default=0) + 1)
    return [fence, text, fence]


def escape_md(text: str) -> str:
    """Escape Markdown syntax characters."""
    return re.sub(r"([\\`*_~!\[\]<>#|])", r"\\\1", text)


def article_lines(article: Article, save_photo, save_motion) -> list[str]:
    """Render an attached X Article into Markdown lines."""
    lines = ["", "## X 文章：" + escape_md(" ".join(article.title.split())), ""]
    if article.url:
        lines.extend([f"原文链接：<{article.url}>", ""])
    if article.cover:
        lines.extend([save_photo(article.cover, "article-cover", "文章封面"), ""])

    doc = article.document
    state = doc.get("content_state") or {}
    blocks = lookup(state, "blocks")
    if not isinstance(blocks, list) or not blocks:
        if doc.get("plain_text"):
            lines.extend(literal_block(doc["plain_text"]))
        else:
            lines.extend(["（公开页面只提供文章预览，未获取全文。）", ""])
            if doc.get("preview_text"):
                lines.extend(literal_block(doc["preview_text"]))
        return lines

    raw_entities = state.get("entity_map") or state.get("entityMap") or {}
    if isinstance(raw_entities, list):
        entities = {
            str(entry["key"]): entry.get("value")
            for entry in raw_entities
            if isinstance(entry, dict) and "key" in entry
        }
    else:
        entities = raw_entities if isinstance(raw_entities, dict) else {}
    media = {
        str(item.get("media_id")): item.get("media_info")
        for item in (doc.get("media_entities") or [])
        if isinstance(item, dict)
    }

    image_index = 0
    motion_index = 0
    list_index = 0
    for block in blocks:
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        text = block.get("text") or ""
        if kind != "ordered-list-item":
            list_index = 0
        if kind == "atomic":
            for span in block.get("entity_ranges") or block.get("entityRanges") or []:
                entity = entities.get(str(span.get("key"))) or {}
                if entity.get("type") == "MARKDOWN":
                    snippet = lookup(entity, "data", "markdown") or ""
                    if snippet:
                        match = re.fullmatch(r"(`{3,})[^`\n]*\n(.*)\n\1[ \t]*", snippet.strip(), re.S)
                        lines.extend([*literal_block(match[2] if match else snippet), ""])
                elif entity.get("type") == "MEDIA":
                    for item in lookup(entity, "data", "media_items") or []:
                        info = media.get(str(item.get("media_id"))) or {}
                        media_type = info.get("__typename")
                        if media_type == "ApiImage" or str(item.get("media_category", "")).lower().endswith(
                            "image"
                        ):
                            image_index += 1
                            lines.extend(
                                [
                                    save_photo(
                                        info.get("original_img_url"),
                                        f"article-{image_index:02d}",
                                        f"文章图片 {image_index}",
                                    ),
                                    "",
                                ]
                            )
                        elif media_type in {"ApiGif", "ApiVideo"} or str(
                            item.get("media_category", "")
                        ).lower().endswith(("gif", "video")):
                            motion_index += 1
                            m_kind = (
                                "gif"
                                if media_type == "ApiGif"
                                or str(item.get("media_category", "")).lower().endswith("gif")
                                else "video"
                            )
                            source = motion_source(
                                info.get("variants"), info.get("original_img_url"), info.get("url")
                            )
                            label = f"文章{'动图' if m_kind == 'gif' else '视频'} {motion_index}"
                            lines.extend(
                                save_motion(
                                    Motion(m_kind, source), f"article-motion-{motion_index:02d}", label
                                )
                            )
                        else:
                            lines.extend(["（文章内嵌媒体未导出）", ""])
            continue
        if not text:
            continue
        text = escape_md(text)
        if kind in {"header-one", "header-two", "header-three"}:
            text = (
                {"header-one": "### ", "header-two": "#### ", "header-three": "##### "}[kind]
                + text.replace("\n", " ")
            )
        elif kind == "ordered-list-item":
            list_index += 1
            text = f"{list_index}. " + text.replace("\n", "\n   ")
        elif kind == "unordered-list-item":
            text = "- " + text.replace("\n", "\n  ")
        lines.extend([text, ""])
    return lines


def export_post(
    post: Post,
    output_dir: Path,
    timeout: float,
    settings: GifSettings = GifSettings(),
    on_progress: Callable[[str], None] | None = None,
    on_warning: Callable[[str], None] | None = None,
) -> tuple[Path, ExportCounts]:
    """Export a Post and all its media into a local Markdown file + asset folder."""
    stem = f"x_{post.id}"
    output_dir.mkdir(parents=True, exist_ok=True)
    photo_dir = output_dir / (stem + "_images")

    def notify(msg: str) -> None:
        if on_progress is not None:
            on_progress(msg)

    def warn(msg: str) -> None:
        if on_warning is not None:
            on_warning(msg)
        else:
            print(msg, file=sys.stderr)

    lines = [
        "# X 推文",
        "",
        f"- 原链接：<{post.url}>",
        f"- 推文 ID：`{post.id}`",
        f"- 作者用户名：{f'@{post.handle}' if post.handle else '未提供'}",
        f"- 作者用户 ID：`{post.author_id}`",
        f"- 发布时间：`{post.published.isoformat(sep=' ', timespec='seconds')}`",
        "",
        "## 推文原文",
        "",
    ]
    lines.extend(literal_block(post.text) if post.text else ["（无文字正文）"])
    counts = ExportCounts()
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")

    def save_photo(url: str | None, basename: str, label: str) -> str:
        notify(f"正在下载 {label}...")
        try:
            data, ext = fetch_photo(url, timeout)
            photo_dir.mkdir(exist_ok=True)
            filename = f"{basename}.{ext}"
            atomic_write(photo_dir / filename, data)
        except DOWNLOAD_ERRORS as exc:
            counts.failures += 1
            warn(f"{label} 下载失败：{error_message(exc)}")
            return f"- {label}下载失败，请重试。"
        counts.photos += 1
        return f"![{label}]({photo_dir.name}/{filename})"

    def save_motion(motion: Motion, basename: str, label: str) -> list[str]:
        notify(f"正在下载 {label}...")
        try:
            if motion.source is None:
                raise ExportError("X 未提供可下载的 MP4 或 GIF 地址。")
            url, ext = motion.source
            photo_dir.mkdir(exist_ok=True)
            original = photo_dir / f"{basename}.{ext}"
            download_motion(url, original, timeout)
        except DOWNLOAD_ERRORS as exc:
            counts.failures += 1
            warn(f"{label} 下载失败：{error_message(exc)}")
            return [f"（{label}下载失败。）", ""]
        counts.originals += 1
        if ext == "gif":
            counts.gifs += 1
            return [f"![{label}]({photo_dir.name}/{original.name})", ""]
        link = f"> [原始 MP4：{label}]({photo_dir.name}/{original.name})"
        details = [link, ">", f"> **原始 MP4 参数：** {mp4_details(original, ffprobe)}"]
        preview = photo_dir / f"{basename}.gif"
        notify(f"正在将 {label} 转换为 GIF 预览...")
        try:
            width, height = make_gif(original, preview, settings, ffmpeg)
        except DOWNLOAD_ERRORS as exc:
            counts.failures += 1
            warn(f"{label}：{error_message(exc)}")
            return details + [">", "> （GIF 预览未生成。）", ""]
        counts.gifs += 1
        duration = f"最多前 {settings.seconds} 秒" if settings.seconds is not None else "整段视频"
        gif_details = (
            f"> **GIF 预览参数：** {width} × {height} px（最长边上限 {settings.max_edge} px）"
            f" · 目标帧率 {settings.fps} fps · {duration} · 无声"
        )
        return details + [">", gif_details, "", f"![{label} GIF 预览]({photo_dir.name}/{preview.name})", ""]

    if post.article:
        notify("正在整理并导出 X 长文章内容...")
        lines.extend(article_lines(post.article, save_photo, save_motion))
    lines.extend(["", "## 推文媒体附件", ""])
    if not (post.photos or post.motions):
        lines.append("（无媒体附件）")
    for i, url in enumerate(post.photos, 1):
        lines.extend([save_photo(url, f"{i:02d}", f"推文图片 {i}"), ""])
    for i, motion in enumerate(post.motions, 1):
        label = f"推文{'动图' if motion.kind == 'gif' else '视频'} {i}"
        lines.extend(save_motion(motion, f"post-motion-{i:02d}", label))

    notify("正在写入 Markdown 文件...")
    md = output_dir / (stem + ".md")
    atomic_write(md, ("\n".join(lines).rstrip() + "\n").encode("utf-8"))
    return md, counts
