"""Link parsing, public HTML scraping, and authenticated GraphQL fetching."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from getpass import GetPassWarning, getpass
from html.parser import HTMLParser
import json
import os
import re
import sys
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
import warnings

from .models import (
    Article,
    DIGITS,
    ExportError,
    HANDLE,
    JS_STRING,
    LOCAL_TZ,
    Motion,
    PHOTO_PATH,
    POST_HOSTS,
    POST_PATH,
    POST_RESPONSE_LIMIT,
    Post,
    VIDEO_PATH,
    X_TWEET_RESULT_FEATURES,
    X_TWEET_RESULT_ID,
    X_WEB_BEARER,
    lookup,
)


def parse_link(link: str) -> tuple[str, str]:
    """Validate and normalize an X/Twitter single-post URL into (post_id, canonical_url)."""
    link = link.strip()
    if not link:
        raise ExportError("请输入一条推文链接。")
    if "://" not in link:
        link = "https://" + link
    try:
        u = urlsplit(link)
        valid = (
            u.scheme in {"http", "https"}
            and u.hostname in POST_HOSTS
            and not u.username
            and not u.password
            and u.port is None
        )
    except ValueError:
        valid = False
    match = POST_PATH.fullmatch(u.path) if valid else None
    if not match:
        raise ExportError("请输入 X/Twitter 的单条推文链接，例如 https://x.com/jack/status/20。")
    post_id = match[1]
    return post_id, "https://x.com" + u.path[: match.end(1)]


class RestrictedRedirect(HTTPRedirectHandler):
    """Allow HTTPS redirects only to explicitly trusted hostnames."""

    def __init__(self, hosts: set[str]):
        self.hosts = hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        u = urlsplit(newurl)
        if (
            u.scheme != "https"
            or u.hostname not in self.hosts
            or u.username
            or u.password
            or u.port is not None
        ):
            raise ExportError("请求被重定向到了意外的地址。")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class NoSessionRedirect(HTTPRedirectHandler):
    """Refuse redirects on authenticated endpoints so session cookies never leak."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ExportError("X 登录态接口返回重定向，已停止请求，未向目标地址转发 Cookie。")


def fetch(url: str, hosts: set[str], limit: int, timeout: float) -> tuple[bytes, str]:
    """Fetch bounded response bytes from an allowed host."""
    request = Request(url, headers={"User-Agent": "XMarkdownExporter/1.0"})
    with build_opener(RestrictedRedirect(hosts)).open(request, timeout=timeout) as response:
        data = response.read(limit + 1)
        if len(data) > limit:
            raise ExportError(f"响应超过下载上限（{limit // 1024**2} MiB）。")
        return data, response.headers.get_content_type()


class ScriptData(HTMLParser):
    """Read JSON embedded in public HTML without executing its JavaScript."""

    def __init__(self):
        super().__init__()
        self.in_script = False
        self.payloads: list = []

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            self.in_script = True

    def handle_endtag(self, tag):
        if tag == "script":
            self.in_script = False

    def handle_data(self, data):
        if not self.in_script or not any(
            key in data for key in ("full_text", "content_state", "plain_text")
        ):
            return
        raw = data.strip()
        # Plain JSON / legacy initial state and current streamed JSON strings.
        prefix = re.match(r"window\.__INITIAL_(?:STATE|DATA)__\s*=\s*", raw)
        if prefix:
            raw = raw[prefix.end() :]
        if raw.startswith(("{", "[")):
            try:
                payload, _ = json.JSONDecoder().raw_decode(raw)
            except (ValueError, RecursionError):
                pass
            else:
                self.payloads.append(payload)
                return
        for match in JS_STRING.finditer(data):
            literal = match[0]
            if not any(key in literal for key in ("full_text", "content_state", "plain_text")):
                continue
            try:
                self.payloads.append(json.loads(json.loads(literal)))
            except (ValueError, RecursionError):
                continue


def objects(payload):
    """Depth-first iterator yielding all dicts inside nested JSON structures."""
    stack = [payload]
    while stack:
        obj = stack.pop()
        if isinstance(obj, dict):
            yield obj
            stack.extend(reversed(list(obj.values())))
        elif isinstance(obj, list):
            stack.extend(reversed(obj))


def candidates(payload, post_id: str):
    """Yield dict objects whose rest_id or id_str matches post_id."""
    return (obj for obj in objects(payload) if post_id in (obj.get("rest_id"), obj.get("id_str")))


def motion_url(url) -> tuple[str, str] | None:
    """Validate an X video/GIF CDN URL and return (url, ext)."""
    if not isinstance(url, str) or not url or any(ord(c) <= 32 for c in url):
        return None
    try:
        u = urlsplit(url)
    except ValueError:
        return None
    if u.scheme != "https" or u.fragment:
        return None
    if u.netloc.lower() == "video.twimg.com" and VIDEO_PATH.fullmatch(u.path):
        return url, "mp4"
    if u.netloc.lower() == "pbs.twimg.com" and PHOTO_PATH.fullmatch(u.path):
        if u.path.lower().endswith(".gif") or parse_qs(u.query).get("format") == ["gif"]:
            return url, "gif"
    return None


def motion_source(variants, *direct_urls) -> tuple[str, str] | None:
    """Pick the highest-bitrate MP4 or direct GIF source from media variants."""
    choices = []
    for item in variants if isinstance(variants, list) else ():
        if not isinstance(item, dict):
            continue
        source = motion_url(item.get("url"))
        if source:
            bit_rate = item.get("bitrate", item.get("bit_rate", 0))
            choices.append((bit_rate if type(bit_rate) is int else 0, source))
    choices.extend((0, source) for url in direct_urls if (source := motion_url(url)))
    return max(choices, key=lambda choice: (choice[1][1] == "gif", choice[0]))[1] if choices else None


def decode_post(obj: dict, post_id: str):
    """Attempt to decode a candidate JSON object into a scored post tuple."""
    details = obj.get("details") or obj.get("legacy") or obj
    note = lookup(obj, "note_tweet", "note_tweet_results", "result", "text")
    has_note = isinstance(note, str) and bool(note)
    text = note if has_note else lookup(details, "full_text")
    user_result = lookup(obj, "core", "user_results")
    user = lookup(user_result, "result")
    author_id = (
        lookup(user, "rest_id")
        or lookup(user_result, "rest_id")
        or lookup(details, "user_id_str")
    )
    handle = lookup(user, "core", "screen_name") or lookup(user, "legacy", "screen_name")
    if not isinstance(handle, str) or not HANDLE.fullmatch(handle):
        handle = None
    if not isinstance(text, str) or not isinstance(author_id, str) or not DIGITS.fullmatch(author_id):
        return None

    try:
        millis = lookup(details, "created_at_ms")
        if type(millis) is int:
            published = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(milliseconds=millis)
        else:
            published = parsedate_to_datetime(lookup(details, "created_at"))
            if not published.tzinfo:
                return None
        published = published.astimezone(LOCAL_TZ)
    except (ValueError, OverflowError, TypeError, IndexError):
        return None

    media = obj.get("media_entities2")
    if not isinstance(media, list):
        media = lookup(details, "extended_entities", "media")
    if not isinstance(media, list):
        entities = lookup(details, "entities")
        if not isinstance(entities, dict):
            return None  # A partial result cannot confirm the absence of photos.
        media = entities.get("media", [])
    if not isinstance(media, list) or any(
        not isinstance(item, dict) or not item.get("type") for item in media
    ):
        return None

    photos: list[str | None] = []
    motions: list[Motion] = []
    seen_motion = set()
    for item in media:
        if item["type"] == "photo":
            url = item.get("media_url_https")
            if not isinstance(url, str) or not url:
                photos.append(None)
            elif not (source := motion_url(url)) and url not in photos:
                photos.append(url)
            elif source:
                motions.append(Motion("gif", source))
        elif item["type"] in {"video", "animated_gif", "gif"}:
            variants = lookup(item, "video_info", "variants") or item.get("variants")
            source = motion_source(variants, item.get("media_url_https"), item.get("url"))
            key = item.get("id_str") or source
            if key is None or key not in seen_motion:
                if key is not None:
                    seen_motion.add(key)
                kind = "video" if item["type"] == "video" else "gif"
                motions.append(Motion(kind, source))

    article = lookup(obj, "article", "article_results", "result")
    score = (
        has_note,
        len(photos) + len(motions),
        sum(m.source is not None for m in motions),
        isinstance(article, dict),
    )
    return score, (author_id, handle, published, text, tuple(photos), article, tuple(motions))


def post_from_payloads(payloads: list, post_id: str) -> Post | None:
    """Select the richest decoded Post across all extracted payloads."""
    matches = (decode_post(obj, post_id) for payload in payloads for obj in candidates(payload, post_id))
    best = max((match for match in matches if match is not None), key=lambda match: match[0], default=None)
    if best is None:
        return None
    author_id, handle, published, text, photos, article_ref, motions = best[1]
    article = None
    if isinstance(article_ref, dict):
        article_id, node_id = article_ref.get("rest_id"), article_ref.get("id")
        article_url = (
            f"https://x.com/i/article/{article_id}"
            if isinstance(article_id, str) and DIGITS.fullmatch(article_id)
            else None
        )
        # The teaser and full article may live in separate payloads.
        # Match only the article attached to the requested post.
        docs = [article_ref]
        if isinstance(node_id, str) and node_id:
            docs.extend(
                obj
                for payload in payloads
                for obj in objects(payload)
                if obj.get("id") == node_id and obj.get("__typename") == "ArticleEntity"
            )
        doc = max(
            docs,
            key=lambda item: (bool(lookup(item, "content_state", "blocks")), bool(item.get("plain_text"))),
        )
        cover = lookup(doc, "cover_media_results", "result", "media_info", "original_img_url") or lookup(
            article_ref, "cover_media_results", "result", "media_info", "original_img_url"
        )
        article = Article(doc.get("title") or article_ref.get("title") or "X 文章", article_url, cover, doc)
    return Post(post_id, author_id, handle, published, text, photos, article, motions)


def parse_post(html: str, post_id: str) -> Post:
    """Parse a public X HTML page and extract the target Post."""
    parser = ScriptData()
    parser.feed(html)
    parser.close()
    post = post_from_payloads(parser.payloads, post_id)
    if post is None:
        raise ExportError("页面没有提供完整的目标推文数据。推文可能不可公开访问，或 X 修改了页面结构。")
    return post


def fetch_post(url: str, post_id: str, timeout: float) -> Post:
    """Download and parse a public X post page."""
    data, _ = fetch(url, POST_HOSTS, POST_RESPONSE_LIMIT, timeout)
    return parse_post(data.decode("utf-8", errors="replace"), post_id)


def parse_x_cookie(raw: str) -> tuple[str, str]:
    """Extract and validate (cookie_header, csrf_token) from a raw Cookie string."""
    if "\r" in raw or "\n" in raw:
        raise ExportError("请粘贴单行 Cookie 请求头。")
    cleaned = re.sub(r"^cookie:\s*", "", raw.strip(), count=1, flags=re.IGNORECASE)
    session: dict[str, str] = {}
    for part in cleaned.split(";"):
        name, sep, value = part.strip().partition("=")
        if name not in {"auth_token", "ct0"} or not sep:
            continue
        if name in session or not re.fullmatch(r"[A-Za-z0-9._~%+=/-]{1,4096}", value):
            raise ExportError("X Cookie 中的 auth_token 或 ct0 格式不正确。")
        session[name] = value
    if not {"auth_token", "ct0"} <= session.keys():
        raise ExportError("X Cookie 必须同时包含 auth_token 和 ct0。")
    return f"auth_token={session['auth_token']}; ct0={session['ct0']}", session["ct0"]


def read_x_session(prompt: str = "  粘贴自己的 X Cookie（输入不显示，仅本次使用）：") -> tuple[str, str]:
    """Securely read a one-shot X Cookie header from an interactive terminal."""
    if not sys.stdin.isatty():
        raise ExportError("--login 需要在交互式 PowerShell 中使用，不能从管道读取 Cookie。")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            raw = getpass(prompt)
    except GetPassWarning:
        raise ExportError("当前终端不能隐藏输入，已取消 Cookie 读取。") from None
    return parse_x_cookie(raw)


def tweet_result_url(post_id: str) -> str:
    """Construct the GraphQL TweetResultByRestId URL."""
    query_id = os.environ.get("X_TWEET_RESULT_QUERY_ID", X_TWEET_RESULT_ID).strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", query_id):
        raise ExportError("X_TWEET_RESULT_QUERY_ID 格式不正确。")
    query = {
        "variables": {
            "tweetId": post_id,
            "withCommunity": False,
            "includePromotedContent": False,
            "withVoice": False,
        },
        "features": X_TWEET_RESULT_FEATURES,
        "fieldToggles": {"withArticleRichContentState": False},
    }
    params = urlencode({key: json.dumps(value, separators=(",", ":")) for key, value in query.items()})
    return f"https://x.com/i/api/graphql/{query_id}/TweetResultByRestId?{params}"


def fetch_logged_in_post(post_id: str, timeout: float, cookie: str, csrf: str) -> Post:
    """Fetch a post via X's GraphQL endpoint using a user-supplied session cookie."""
    request = Request(
        tweet_result_url(post_id),
        headers={
            "Accept": "application/json",
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "Referer": "https://x.com/",
            "x-twitter-active-user": "yes",
            "x-twitter-auth-type": "OAuth2Session",
            "x-twitter-client-language": "en",
        },
    )
    request.add_unredirected_header("Authorization", f"Bearer {X_WEB_BEARER}")
    request.add_unredirected_header("Cookie", cookie)
    request.add_unredirected_header("X-Csrf-Token", csrf)
    try:
        with build_opener(NoSessionRedirect()).open(request, timeout=timeout) as response:
            data = response.read(POST_RESPONSE_LIMIT + 1)
    except HTTPError as exc:
        if exc.code in {400, 401, 403, 404}:
            exc.close()
            if exc.code == 404:
                raise ExportError(
                    "X 的 TweetResultByRestId 接口返回 HTTP 404：接口可能已变更，或当前账号不可见。"
                ) from None
            if exc.code == 400:
                raise ExportError(
                    "X 的 TweetResultByRestId 接口返回 HTTP 400：接口参数可能已变更。"
                ) from None
            raise ExportError(
                f"X 拒绝登录态请求（HTTP {exc.code}）；请检查 Cookie 是否有效以及账号是否有权查看该推文。"
            ) from None
        raise

    if len(data) > POST_RESPONSE_LIMIT:
        raise ExportError("X 登录态响应超过下载上限（8 MiB）。")
    try:
        payload = json.loads(data)
    except (ValueError, RecursionError):
        raise ExportError("X 登录态接口未返回有效 JSON，接口可能已变更。") from None

    result = lookup(payload, "data", "tweetResult", "result")
    post = post_from_payloads([result], post_id)
    if post is not None:
        return post
    errors = lookup(payload, "errors")
    if isinstance(errors, list) and any(lookup(error, "code") in (32, 89, 215, 353) for error in errors):
        raise ExportError("X 未接受登录态，请确认 auth_token 和 ct0 来自同一个有效会话。")
    if lookup(result, "__typename") in ("TweetUnavailable", "TweetTombstone"):
        raise ExportError("X 已响应，但未向当前账号开放这条推文。请在同一账号的浏览器中确认可见性和年龄设置。")
    raise ExportError("X 未向当前账号返回完整的目标推文：可能无权查看、推文不可用，或接口已变更。")
