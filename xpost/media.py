"""Media downloading (photos, MP4, GIF), FFprobe inspection, and FFmpeg GIF generation."""

from __future__ import annotations

from fractions import Fraction
import json
from pathlib import Path
import subprocess
from tempfile import NamedTemporaryFile, TemporaryDirectory
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, build_opener

from .fetcher import RestrictedRedirect, fetch, motion_url
from .models import (
    DIGITS,
    ExportError,
    GIF_LIMIT,
    GifSettings,
    IMAGE_TYPES,
    PHOTO_PATH,
    VIDEO_LIMIT,
    lookup,
)


def fetch_photo(url: str | None, timeout: float) -> tuple[bytes, str]:
    """Download an image from pbs.twimg.com at orig (falling back to large) resolution."""
    if not url:
        raise ExportError("X 未提供图片地址。")
    u = urlsplit(url)
    if (
        u.scheme != "https"
        or u.netloc.lower() != "pbs.twimg.com"
        or not PHOTO_PATH.fullmatch(u.path)
    ):
        raise ExportError("图片不是受支持的 X 附图地址。")
    query = parse_qs(u.query)
    image_format = query.get("format", [""])[0]
    params = {"format": image_format} if image_format in IMAGE_TYPES.values() else {}
    base = "https://pbs.twimg.com" + u.path
    try:
        data, content_type = fetch(
            base + "?" + urlencode({**params, "name": "orig"}),
            {"pbs.twimg.com"},
            64 * 1024**2,
            timeout,
        )
    except HTTPError as exc:
        if exc.code not in {400, 404}:
            raise
        exc.close()
        alt_url = base + "?" + urlencode({**params, "name": "large"})
        data, content_type = fetch(alt_url, {"pbs.twimg.com"}, 64 * 1024**2, timeout)
    ext = IMAGE_TYPES.get(content_type)
    if not ext or not data:
        raise ExportError("X 返回了空文件或不支持的图片格式。")
    return data, ext


def valid_motion_header(header: bytes, ext: str) -> bool:
    """Verify magic bytes for GIF or MP4/ISO-BMFF containers."""
    if ext == "gif":
        return header.startswith((b"GIF87a", b"GIF89a"))
    return len(header) >= 12 and header[4:8] in {b"ftyp", b"moov", b"mdat", b"wide", b"free"}


def download_motion(url: str, destination: Path, timeout: float) -> None:
    """Stream-download an MP4 or GIF to destination atomically with size and header checks."""
    source = motion_url(url)
    ext = destination.suffix[1:]
    if source != (url, ext):
        raise ExportError("不是受支持的 X 视频或 GIF 下载地址。")
    host = urlsplit(url).hostname
    limit = GIF_LIMIT if ext == "gif" else VIDEO_LIMIT
    req = Request(url, headers={"User-Agent": "XMarkdownExporter/1.0"})
    temp = None
    try:
        with build_opener(RestrictedRedirect({host})).open(req, timeout=timeout) as response:
            length = response.headers.get("Content-Length", "")
            expected = int(length) if length.isdecimal() else None
            if expected is not None and expected > limit:
                raise ExportError(f"媒体超过 {limit // 1024**2} MiB 下载上限。")
            head = response.read(16)
            if not valid_motion_header(head, ext):
                raise ExportError(f"X 返回的数据不是有效的 {ext.upper()} 文件。")
            with NamedTemporaryFile(dir=destination.parent, suffix=".part", delete=False) as f:
                temp = Path(f.name)
                f.write(head)
                total = len(head)
                while chunk := response.read(1024**2):
                    total += len(chunk)
                    if total > limit:
                        raise ExportError(f"媒体超过 {limit // 1024**2} MiB 下载上限。")
                    f.write(chunk)
                if expected is not None and expected != total:
                    raise ExportError("媒体下载不完整。")
        temp.replace(destination)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def mp4_details(source: Path, ffprobe: str | None) -> str:
    """Inspect resolution, frame rate, and bitrate of a local MP4 via FFprobe."""
    if not ffprobe:
        return "未检测到 FFprobe，无法读取视频参数。"
    try:
        result = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-protocol_whitelist",
                "file",
                "-f",
                "mov",
                "-select_streams",
                "V:0",
                "-show_entries",
                "stream=width,height,avg_frame_rate,bit_rate:format=bit_rate",
                "-of",
                "json",
                "-i",
                str(source.absolute()),
            ],
            capture_output=True,
            encoding="utf-8",
            check=True,
            timeout=15,
        )
        metadata = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return "FFprobe 未能读取视频参数。"

    streams = lookup(metadata, "streams")
    if not isinstance(streams, list) or not streams or not isinstance(streams[0], dict):
        return "FFprobe 未找到视频流。"
    stream = streams[0]
    width, height = stream.get("width"), stream.get("height")
    resolution = "未知"
    if type(width) is int and type(height) is int and width > 0 and height > 0:
        resolution = f"{width} × {height} px"
    try:
        fps = float(Fraction(stream.get("avg_frame_rate") or "0"))
    except (TypeError, ValueError, ZeroDivisionError, OverflowError):
        fps = 0
    frame_rate = f"{fps:.2f}".rstrip("0").rstrip(".") + " fps" if fps > 0 else "未知"

    bitrate = "视频流平均码率 未知"
    for label, value in (
        ("视频流平均码率", stream.get("bit_rate")),
        ("文件总平均码率", lookup(metadata, "format", "bit_rate")),
    ):
        digits = str(value)
        if DIGITS.fullmatch(digits) and (rate := int(digits)) > 0:
            bitrate = f"{label} {rate / 1000:.1f} kb/s"
            break
    return f"分辨率 {resolution} · 平均帧率 {frame_rate} · {bitrate}"


def make_gif(
    source: Path,
    destination: Path,
    settings: GifSettings,
    ffmpeg: str | None,
) -> tuple[int, int]:
    """Convert an MP4 video into a two-pass palette-optimized GIF preview."""
    if not ffmpeg:
        raise ExportError("未找到 FFmpeg；原视频已保存。安装 FFmpeg 并加入 PATH 后可重试生成 GIF。")
    edge = settings.max_edge
    scale = (
        f"fps={settings.fps},scale=w='min({edge},iw)':h='min({edge},ih)':"
        "force_original_aspect_ratio=decrease:flags=lanczos,setsar=1"
    )
    if settings.seconds is not None:
        scale = f"trim=duration={settings.seconds}," + scale

    # Separate palette generation avoids buffering all decoded frames in a split filter.
    # Force known formats and allow only local file input to FFmpeg.
    base = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-y",
        "-filter_threads",
        "2",
        "-filter_complex_threads",
        "2",
        "-protocol_whitelist",
        "file",
        "-threads",
        "2",
        "-f",
        "mov",
        "-i",
        str(source),
    ]

    def run(args: list[str]) -> None:
        try:
            result = subprocess.run(
                base + args,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                encoding="utf-8",
                errors="replace",
                timeout=300,
            )
        except subprocess.TimeoutExpired as exc:
            raise ExportError("生成 GIF 超时；可用 --gif-seconds 缩短预览。") from exc
        if result.returncode:
            detail = result.stderr.strip().splitlines()
            raise ExportError("FFmpeg 转换失败。" + (" " + detail[-1] if detail else ""))

    with TemporaryDirectory(dir=destination.parent, prefix=".gif-") as tmp:
        palette = str(Path(tmp) / "palette.png")
        gif = Path(tmp) / "preview.gif"
        run(
            [
                "-map",
                "0:v:0",
                "-an",
                "-vf",
                scale + ",palettegen=max_colors=128:stats_mode=diff",
                "-frames:v",
                "1",
                "-update",
                "1",
                palette,
            ]
        )
        run(
            [
                "-protocol_whitelist",
                "file",
                "-f",
                "image2",
                "-i",
                palette,
                "-filter_complex",
                f"[0:v:0]{scale}[v];[v][1:v:0]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle[out]",
                "-map",
                "[out]",
                "-an",
                "-loop",
                "0",
                "-fs",
                str(GIF_LIMIT),
                str(gif),
            ]
        )
        if gif.stat().st_size >= GIF_LIMIT:
            raise ExportError("生成的 GIF 达到 128 MiB 上限；可缩小尺寸或缩短预览。")
        with gif.open("rb") as f:
            header = f.read(10)
        if len(header) < 10 or not valid_motion_header(header, "gif"):
            raise ExportError("FFmpeg 未生成有效 GIF。")
        gif.replace(destination)
        # The GIF logical screen descriptor stores the canvas width and height.
        return int.from_bytes(header[6:8], "little"), int.from_bytes(header[8:10], "little")
