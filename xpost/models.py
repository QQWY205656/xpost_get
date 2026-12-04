"""Core data models, constants, and shared error helpers."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
import re
from urllib.error import HTTPError, URLError

POST_HOSTS = {
    "x.com",
    "www.x.com",
    "mobile.x.com",
    "twitter.com",
    "www.twitter.com",
    "mobile.twitter.com",
}
POST_PATH = re.compile(
    r"/(?:i/web|[A-Za-z0-9_]{1,15})/status/([0-9]{1,20})(?:/(?:photo|video)/[0-9]+)?/?"
)
HANDLE = re.compile(r"[A-Za-z0-9_]{1,15}")
DIGITS = re.compile(r"[0-9]{1,20}")
PHOTO_PATH = re.compile(r"/media/[A-Za-z0-9_-]+(?:\.(?:jpe?g|png|webp|gif|avif))?")
VIDEO_PATH = re.compile(r"/[A-Za-z0-9_/-]+\.mp4", re.I)

VIDEO_LIMIT = 512 * 1024**2
GIF_LIMIT = 128 * 1024**2
POST_RESPONSE_LIMIT = 8 * 1024**2

JS_STRING = re.compile(r'"(?:[^"\\]|\\.)*"')
IMAGE_TYPES = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/gif": "gif",
    "image/avif": "avif",
}
LOCAL_TZ = timezone(timedelta(hours=8))

# Public web-client bearer and single-post query settings, as used by yt-dlp.
X_WEB_BEARER = (
    "AAAAAAAAAAAAAAAAAAAAANRILgAAAAAAnNwIzUejRCOuH5E6I8xnZz4puTs%3D"
    "1Zv7ttfk8LF81IUq16cHjhLTvJu4FA33AGWWjCpTnA"
)
X_TWEET_RESULT_ID = "2ICDjqPd81tulZcYrtpTuQ"
X_TWEET_RESULT_FEATURES = {
    "responsive_web_graphql_exclude_directive_enabled": True,
    "verified_phone_label_enabled": False,
    "creator_subscriptions_tweet_preview_api_enabled": True,
    "tweetypie_unmention_optimization_enabled": True,
    "responsive_web_edit_tweet_api_enabled": True,
    "graphql_is_translatable_rweb_tweet_is_translatable_enabled": True,
    "view_counts_everywhere_api_enabled": True,
    "longform_notetweets_consumption_enabled": True,
    "responsive_web_twitter_article_tweet_consumption_enabled": False,
    "responsive_web_media_download_video_enabled": False,
    "responsive_web_graphql_timeline_navigation_enabled": True,
    "responsive_web_graphql_skip_user_profile_image_extensions_enabled": False,
    "tweet_awards_web_tipping_enabled": False,
    "freedom_of_speech_not_reach_fetch_enabled": True,
    "standardized_nudges_misinfo": True,
    "tweet_with_visibility_results_prefer_gql_limited_actions_policy_enabled": True,
    "longform_notetweets_rich_text_read_enabled": True,
    "longform_notetweets_inline_media_enabled": True,
    "responsive_web_enhance_cards_enabled": False,
}


class ExportError(Exception):
    """Domain error raised when a post or its media cannot be exported."""


DOWNLOAD_ERRORS = (ExportError, OSError, HTTPException, ValueError)


@dataclass(frozen=True)
class Article:
    title: str
    url: str | None
    cover: str | None
    document: dict


@dataclass(frozen=True)
class Motion:
    kind: str
    source: tuple[str, str] | None  # (CDN URL, file extension)


@dataclass(frozen=True)
class GifSettings:
    fps: int = 10
    max_edge: int = 480
    seconds: int | None = None


@dataclass
class ExportCounts:
    photos: int = 0
    originals: int = 0
    gifs: int = 0
    failures: int = 0


@dataclass(frozen=True)
class Post:
    id: str
    author_id: str
    handle: str | None
    published: datetime
    text: str
    photos: tuple[str | None, ...]
    article: Article | None = None
    motions: tuple[Motion, ...] = ()

    @property
    def url(self) -> str:
        return f"https://x.com/{self.handle or 'i/web'}/status/{self.id}"


def lookup(obj, *keys):
    """Safely traverse nested dicts by keys."""
    for key in keys:
        if not isinstance(obj, dict):
            return None
        obj = obj.get(key)
    return obj


def error_message(exc: Exception) -> str:
    """Convert network and export exceptions into user-friendly Chinese text."""
    if isinstance(exc, HTTPError):
        code = exc.code
        exc.close()
        return {
            401: "需要登录或授权（HTTP 401）。",
            403: "X 拒绝公开访问（HTTP 403）。",
            404: "地址未找到或内容不可公开访问（HTTP 404）。",
            429: "X 限制了请求频率（HTTP 429），请稍后重试。",
        }.get(code, f"服务器返回 HTTP {code}。")
    if isinstance(exc, TimeoutError):
        return "请求超时，请检查网络后重试。"
    if isinstance(exc, URLError):
        return f"无法连接到 X 或其图片服务器：{exc.reason}"
    return str(exc)
