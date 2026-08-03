#!/usr/bin/env python3
"""Extract text and optional image descriptions from WeChat public articles."""

from __future__ import annotations

import argparse
import base64
import dataclasses
import datetime as dt
import hashlib
import html
import json
import mimetypes
import os
import re
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

try:
    import requests
except ImportError as exc:  # pragma: no cover - startup guard
    raise SystemExit("Missing dependency: requests. Install with: pip install requests") from exc

try:
    from bs4 import BeautifulSoup, Comment, Tag
except ImportError as exc:  # pragma: no cover - startup guard
    raise SystemExit("Missing dependency: beautifulsoup4. Install with: pip install beautifulsoup4") from exc


DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/125.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.7",
    "Referer": "https://mp.weixin.qq.com/",
}

IMAGE_HEADERS = {
    "User-Agent": DEFAULT_HEADERS["User-Agent"],
    "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
    "Referer": "https://mp.weixin.qq.com/",
}

SKIP_TAGS = {"script", "style", "noscript", "svg", "canvas", "iframe", "video", "audio"}
PRIMARY_TEXT_TAGS = {"p", "li", "blockquote", "h1", "h2", "h3", "h4", "h5", "h6", "pre", "td", "th"}
FALLBACK_TEXT_TAGS = {"section", "div"}
IMG_ATTRS = ("data-src", "data-original", "data-backsrc", "src")
BACKGROUND_RE = re.compile(r"url\((['\"]?)(.*?)\1\)", re.IGNORECASE)
THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


@dataclasses.dataclass
class ArticleImage:
    index: int
    url: str
    alt: str = ""
    width: str = ""
    height: str = ""
    local_path: str | None = None
    relevance: dict[str, Any] | None = None
    skipped_reason: str | None = None
    analysis: str | None = None
    filter_usage: dict[str, Any] | None = None
    analysis_usage: dict[str, Any] | None = None
    error: str | None = None


@dataclasses.dataclass
class MiniMaxResult:
    content: str
    usage: dict[str, Any] | None = None


@dataclasses.dataclass
class ArticleData:
    source_url: str
    final_url: str
    fetched_at: str
    metadata: dict[str, Any]
    text_blocks: list[str]
    images: list[ArticleImage]
    raw_html_path: str | None = None

    @property
    def text(self) -> str:
        return "\n\n".join(self.text_blocks).strip()


def normalize_space(value: str) -> str:
    value = html.unescape(value or "")
    value = value.replace("\u00a0", " ")
    value = re.sub(r"[ \t\r\f\v]+", " ", value)
    value = re.sub(r"\n{3,}", "\n\n", value)
    return value.strip()


def strip_thinking(value: str) -> str:
    return normalize_space(THINK_RE.sub("", value or ""))


def load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def request_with_retries(
    session: requests.Session,
    method: str,
    url: str,
    *,
    retries: int = 3,
    retry_sleep: float = 2.0,
    **kwargs: Any,
) -> requests.Response:
    last_error: Exception | None = None
    for attempt in range(retries + 1):
        try:
            response = session.request(method, url, **kwargs)
            if response.status_code not in {408, 409, 425, 429, 500, 502, 503, 504}:
                return response
            last_error = requests.HTTPError(f"HTTP {response.status_code}: {response.text[:300]}")
        except requests.RequestException as exc:
            last_error = exc
        if attempt < retries:
            time.sleep(retry_sleep * (attempt + 1))
    if last_error:
        raise last_error
    raise RuntimeError("request failed without response")


def fetch_html(url: str, timeout: int, retries: int) -> tuple[str, str]:
    session = requests.Session()
    response = request_with_retries(
        session,
        "GET",
        url,
        headers=DEFAULT_HEADERS,
        timeout=timeout,
        retries=retries,
    )
    response.raise_for_status()
    if not response.encoding or response.encoding.lower() == "iso-8859-1":
        response.encoding = response.apparent_encoding or "utf-8"
    return response.text, response.url


def find_js_string(html_text: str, names: tuple[str, ...]) -> str:
    for name in names:
        pattern = re.compile(
            rf"(?:var\s+)?{re.escape(name)}\s*=\s*(['\"])(.*?)\1(?:\.html\(false\))?\s*;",
            re.DOTALL,
        )
        match = pattern.search(html_text)
        if match:
            return normalize_space(_decode_js_string(match.group(2)))
    return ""


def find_js_number(html_text: str, names: tuple[str, ...]) -> str:
    for name in names:
        pattern = re.compile(rf"(?:var\s+)?{re.escape(name)}\s*=\s*['\"]?([0-9]+)['\"]?\s*;")
        match = pattern.search(html_text)
        if match:
            return match.group(1)
    return ""


def _decode_js_string(value: str) -> str:
    value = value.replace(r"\/", "/")
    if "\\" not in value:
        return value
    try:
        return bytes(value, "utf-8").decode("unicode_escape")
    except UnicodeDecodeError:
        return value


def meta_content(soup: BeautifulSoup, *selectors: str) -> str:
    for selector in selectors:
        node = soup.select_one(selector)
        if node:
            content = node.get("content") or node.get_text(" ", strip=True)
            content = normalize_space(str(content))
            if content:
                return content
    return ""


def parse_publish_time(html_text: str, soup: BeautifulSoup) -> str:
    visible_time = meta_content(soup, "#publish_time", "em#publish_time")
    if visible_time:
        return visible_time
    timestamp = find_js_number(html_text, ("ct", "publish_time"))
    if timestamp:
        try:
            return dt.datetime.fromtimestamp(int(timestamp), tz=dt.timezone.utc).astimezone().isoformat()
        except (ValueError, OSError):
            return timestamp
    return ""


def extract_metadata(html_text: str, soup: BeautifulSoup) -> dict[str, Any]:
    title = (
        normalize_space(soup.select_one("#activity-name").get_text(" ", strip=True))
        if soup.select_one("#activity-name")
        else ""
    )
    title = title or meta_content(soup, 'meta[property="og:title"]', 'meta[name="twitter:title"]')
    title = title or find_js_string(html_text, ("msg_title", "title"))

    account = (
        normalize_space(soup.select_one("#js_name").get_text(" ", strip=True))
        if soup.select_one("#js_name")
        else ""
    )
    account = account or find_js_string(html_text, ("nickname", "user_name"))
    summary = (
        meta_content(soup, 'meta[name="description"]', 'meta[property="og:description"]')
        or find_js_string(html_text, ("msg_desc",))
    )
    cover = (
        meta_content(soup, 'meta[property="og:image"]', 'meta[name="twitter:image"]')
        or find_js_string(html_text, ("msg_cdn_url", "cdn_url"))
    )
    biz = find_js_string(html_text, ("biz", "__biz"))

    return {
        "title": title,
        "account": account,
        "publish_time": parse_publish_time(html_text, soup),
        "summary": summary,
        "cover": cover,
        "biz": biz,
    }


def find_content_container(soup: BeautifulSoup) -> Tag:
    for selector in ("#js_content", "#img-content", "article", ".rich_media_content"):
        node = soup.select_one(selector)
        if isinstance(node, Tag):
            return node
    body = soup.body
    if isinstance(body, Tag):
        return body
    raise ValueError("No article content container found in HTML")


def clean_content(container: Tag) -> None:
    for node in list(container.find_all(SKIP_TAGS)):
        node.decompose()
    for comment in list(container.find_all(string=lambda text: isinstance(text, Comment))):
        comment.extract()


def has_nested_text_block(tag: Tag) -> bool:
    for child in tag.find_all(PRIMARY_TEXT_TAGS | FALLBACK_TEXT_TAGS):
        if child is not tag and normalize_space(child.get_text(" ", strip=True)):
            return True
    return False


def append_unique(blocks: list[str], text: str) -> None:
    text = normalize_space(text)
    if not text:
        return
    if blocks:
        last = blocks[-1]
        if text == last:
            return
        if len(text) > 20 and text in last:
            return
        if len(last) > 20 and last in text:
            blocks[-1] = text
            return
    blocks.append(text)


def extract_text_blocks(container: Tag) -> list[str]:
    blocks: list[str] = []
    for tag in container.find_all(PRIMARY_TEXT_TAGS | FALLBACK_TEXT_TAGS):
        if tag.name in SKIP_TAGS:
            continue
        if tag.name in FALLBACK_TEXT_TAGS and has_nested_text_block(tag):
            continue
        text = normalize_space(tag.get_text(" ", strip=True))
        append_unique(blocks, text)

    if not blocks:
        text = normalize_space(container.get_text("\n", strip=True))
        for line in text.splitlines():
            append_unique(blocks, line)
    return blocks


def normalize_url(raw_url: str, base_url: str) -> str:
    raw_url = html.unescape((raw_url or "").strip())
    if not raw_url or raw_url.startswith("data:"):
        return ""
    if raw_url.startswith("//"):
        raw_url = "https:" + raw_url
    return urljoin(base_url, raw_url)


def image_url_from_tag(tag: Tag, base_url: str) -> str:
    for attr in IMG_ATTRS:
        value = tag.get(attr)
        if value:
            url = normalize_url(str(value), base_url)
            if url:
                return url
    return ""


def extract_background_urls(tag: Tag, base_url: str) -> list[str]:
    style = str(tag.get("style") or "")
    urls = []
    for match in BACKGROUND_RE.finditer(style):
        url = normalize_url(match.group(2), base_url)
        if url:
            urls.append(url)
    return urls


def extract_images(container: Tag, base_url: str) -> list[ArticleImage]:
    seen: set[str] = set()
    images: list[ArticleImage] = []

    def add_image(url: str, tag: Tag | None = None) -> None:
        if not url or url in seen:
            return
        seen.add(url)
        alt = normalize_space(str(tag.get("alt") or "")) if tag else ""
        width = normalize_space(str(tag.get("width") or tag.get("data-w") or "")) if tag else ""
        height = normalize_space(str(tag.get("height") or tag.get("data-h") or "")) if tag else ""
        images.append(ArticleImage(index=len(images) + 1, url=url, alt=alt, width=width, height=height))

    for img in container.find_all("img"):
        if isinstance(img, Tag):
            add_image(image_url_from_tag(img, base_url), img)
    for tag in container.find_all(True):
        if isinstance(tag, Tag):
            for bg_url in extract_background_urls(tag, base_url):
                add_image(bg_url, tag)
    return images


def parse_article(html_text: str, source_url: str, final_url: str) -> ArticleData:
    soup = BeautifulSoup(html_text, "html.parser")
    container = find_content_container(soup)
    clean_content(container)
    metadata = extract_metadata(html_text, soup)
    text_blocks = extract_text_blocks(container)
    images = extract_images(container, final_url or source_url)
    return ArticleData(
        source_url=source_url,
        final_url=final_url or source_url,
        fetched_at=dt.datetime.now(dt.timezone.utc).astimezone().isoformat(),
        metadata=metadata,
        text_blocks=text_blocks,
        images=images,
    )


def safe_slug(value: str, fallback: str) -> str:
    value = normalize_space(value)
    value = re.sub(r"[\\/:*?\"<>|\r\n\t]+", "-", value)
    value = re.sub(r"\s+", "-", value).strip("-._ ")
    if not value:
        value = fallback
    return value[:80]


def output_dir_for(article: ArticleData, root: Path) -> Path:
    title = str(article.metadata.get("title") or "")
    digest = hashlib.sha1(article.final_url.encode("utf-8")).hexdigest()[:8]
    timestamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    return root / f"{timestamp}_{safe_slug(title, digest)}"


def local_image_name(image: ArticleImage, content_type: str | None) -> str:
    parsed = urlparse(image.url)
    suffix = Path(parsed.path).suffix
    if not suffix and content_type:
        suffix = mimetypes.guess_extension(content_type.split(";", 1)[0].strip()) or ""
    if not suffix:
        suffix = ".img"
    return f"image_{image.index:03d}{suffix}"


def download_image(
    session: requests.Session,
    image: ArticleImage,
    image_dir: Path,
    timeout: int,
    retries: int,
    max_bytes: int,
) -> bytes:
    response = request_with_retries(
        session,
        "GET",
        image.url,
        headers=IMAGE_HEADERS,
        timeout=timeout,
        retries=retries,
        stream=True,
    )
    response.raise_for_status()
    content_type = response.headers.get("Content-Type", "")
    chunks: list[bytes] = []
    total = 0
    for chunk in response.iter_content(chunk_size=65536):
        if not chunk:
            continue
        total += len(chunk)
        if total > max_bytes:
            raise ValueError(f"image exceeds max size: {total} > {max_bytes}")
        chunks.append(chunk)
    data = b"".join(chunks)
    image_dir.mkdir(parents=True, exist_ok=True)
    image_path = image_dir / local_image_name(image, content_type)
    image_path.write_bytes(data)
    image.local_path = str(image_path)
    return data


def bytes_to_data_url(data: bytes, image_path: str | None, fallback_url: str) -> str:
    mime_type = ""
    if image_path:
        mime_type = mimetypes.guess_type(image_path)[0] or ""
    if not mime_type:
        mime_type = mimetypes.guess_type(urlparse(fallback_url).path)[0] or "image/jpeg"
    encoded = base64.b64encode(data).decode("ascii")
    return f"data:{mime_type};base64,{encoded}"


def minimax_endpoint(base_url: str) -> str:
    base_url = base_url.rstrip("/")
    if base_url.endswith("/chat/completions"):
        return base_url
    return f"{base_url}/chat/completions"


def extract_chat_content(data: dict[str, Any]) -> str:
    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError(f"Unexpected MiniMax response: {json.dumps(data, ensure_ascii=False)[:1000]}") from exc
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text") or ""))
            elif isinstance(item, str):
                parts.append(item)
        content = "\n".join(parts)
    return normalize_space(str(content))


def post_minimax_chat(
    payload: dict[str, Any],
    *,
    api_key: str,
    base_url: str,
    timeout: int,
    retries: int,
) -> MiniMaxResult:
    session = requests.Session()
    response = request_with_retries(
        session,
        "POST",
        minimax_endpoint(base_url),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json=payload,
        timeout=timeout,
        retries=retries,
    )
    if response.status_code >= 400:
        raise requests.HTTPError(f"MiniMax HTTP {response.status_code}: {response.text[:1000]}")
    data = response.json()
    usage = data.get("usage")
    if usage is not None and not isinstance(usage, dict):
        usage = {"raw": usage}
    return MiniMaxResult(content=strip_thinking(extract_chat_content(data)), usage=usage)


def extract_json_object(text: str) -> dict[str, Any]:
    text = normalize_space(text)
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?", "", text, flags=re.IGNORECASE).strip()
        text = re.sub(r"```$", "", text).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("no JSON object found")
    return json.loads(text[start : end + 1])


def parse_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in {"true", "yes", "y", "1", "是", "相关", "analyze"}
    return False


def parse_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def parse_relevance_result(content: str) -> dict[str, Any]:
    try:
        data = extract_json_object(content)
    except (json.JSONDecodeError, ValueError):
        return {
            "is_relevant_knowledge": True,
            "confidence": 0.0,
            "category": "unknown",
            "reason": "拦截器返回不是有效 JSON，为避免漏掉有价值图片，默认进入详细分析。",
            "suggested_action": "analyze",
            "raw": content,
        }

    is_relevant = parse_bool(data.get("is_relevant_knowledge"))
    action = normalize_space(str(data.get("suggested_action") or ""))
    confidence = parse_float(data.get("confidence"), 1.0 if is_relevant else 0.0)
    confidence = max(0.0, min(1.0, confidence))
    return {
        "is_relevant_knowledge": is_relevant,
        "confidence": confidence,
        "category": normalize_space(str(data.get("category") or "unknown")),
        "reason": normalize_space(str(data.get("reason") or "")),
        "suggested_action": action or ("analyze" if is_relevant else "skip"),
    }


def should_analyze_relevance(relevance: dict[str, Any], threshold: float) -> bool:
    action = str(relevance.get("suggested_action") or "").strip().lower()
    if action == "analyze" or "分析" in action:
        return True
    if action == "skip" or "跳过" in action:
        return False
    return parse_bool(relevance.get("is_relevant_knowledge")) and parse_float(relevance.get("confidence"), 0.0) >= threshold


def call_minimax_image_relevance_filter(
    image_ref: str,
    image: ArticleImage,
    article: ArticleData,
    *,
    api_key: str,
    base_url: str,
    model: str,
    timeout: int,
    retries: int,
    platform_label: str = "微信公众号",
) -> MiniMaxResult:
    title = str(article.metadata.get("title") or "")
    summary = str(article.metadata.get("summary") or "")
    account = str(article.metadata.get("account") or article.metadata.get("author") or "")
    article_preview = article.text[:1200]
    prompt = (
        f"你是{platform_label}图片拦截器。先判断这张图片是否值得进入详细知识提取。"
        "只输出 JSON，不要输出 Markdown。"
        "\n判定为 analyze 的情况：图片包含文章知识点、代码、工具界面、产品截图、流程图、表格、公式、清单、教程步骤、案例截图，"
        "或图片文字对理解正文有帮助。"
        "\n判定为 skip 的情况：纯表情包、开玩笑的反应图、装饰图、头像、二维码、广告、分割线、无信息封面、重复氛围图。"
        "\n如果不确定，但图片可能包含知识或正文证据，宁可 analyze。"
        "\n输出字段固定为："
        '{"is_relevant_knowledge": true/false, "confidence": 0到1, "category": "knowledge|code_screenshot|tool_ui|diagram|table|quote|meme|decorative|ad|qr_code|unknown", "reason": "一句中文理由", "suggested_action": "analyze或skip"}'
        f"\n文章标题：{title or '未知'}"
        f"\n{platform_label}：{account or '未知'}"
        f"\n文章摘要：{summary or '无'}"
        f"\n正文预览：{article_preview or '无'}"
        f"\n图片序号：{image.index}"
        f"\n已有 alt 文本：{image.alt or '无'}"
    )
    payload = {
        "model": model,
        "messages": [
            {
                "role": "system",
                "content": "你只做图片是否有知识价值的粗筛，必须返回一个 JSON 对象。",
            },
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": image_ref}},
                ],
            },
        ],
        "temperature": 0,
    }
    return post_minimax_chat(payload, api_key=api_key, base_url=base_url, timeout=timeout, retries=retries)


def call_minimax_image_analysis(
    image_ref: str,
    image: ArticleImage,
    article: ArticleData,
    *,
    api_key: str,
    base_url: str,
    model: str,
    timeout: int,
    retries: int,
    platform_label: str = "微信公众号",
) -> MiniMaxResult:
    title = str(article.metadata.get("title") or "")
    account = str(article.metadata.get("account") or article.metadata.get("author") or "")
    prompt = (
        f"请分析这张{platform_label}文章配图，输出中文。"
        "如果图片包含文字、图表、截图、流程图或名单，优先准确提取可读文字和关键信息；"
        "如果只是装饰图，简要说明画面内容。"
        "不要编造看不清的细节。"
        f"\n文章标题：{title or '未知'}"
        f"\n{platform_label}：{account or '未知'}"
        f"\n图片序号：{image.index}"
        f"\n已有 alt 文本：{image.alt or '无'}"
    )
    payload = {
        "model": model,
        "messages": [
            {
                "role": "system",
                "content": "你是严谨的图片信息提取助手，只描述图片中能确定的信息。",
            },
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": image_ref}},
                ],
            },
        ],
        "temperature": 0.1,
    }
    return post_minimax_chat(payload, api_key=api_key, base_url=base_url, timeout=timeout, retries=retries)


def analyze_images(
    article: ArticleData,
    *,
    mode: str,
    api_key: str,
    base_url: str,
    model: str,
    max_images: int,
    image_filter: str,
    relevance_threshold: float,
    image_input: str,
    download_images: bool,
    out_dir: Path,
    timeout: int,
    retries: int,
    max_image_bytes: int,
    platform_label: str = "微信公众号",
) -> None:
    if mode == "never":
        return
    if not article.images:
        return
    selected_images = article.images if max_images <= 0 else article.images[:max_images]
    if not api_key:
        for image in selected_images:
            image.error = "MINIMAX_API_KEY not set; image analysis skipped"
        return

    image_dir = out_dir / "images"
    session = requests.Session()
    total = len(selected_images)
    print(f"[图片] 已发现 {len(article.images)} 张，准备处理 {total} 张。", flush=True)
    for position, image in enumerate(selected_images, 1):
        print(f"[图片] 正在处理 {position}/{total}（原序号 {image.index}）...", flush=True)
        image_ref = image.url
        try:
            data: bytes | None = None
            if download_images or image_input == "data-url":
                data = download_image(session, image, image_dir, timeout, retries, max_image_bytes)
            if image_input == "data-url":
                if data is None and image.local_path:
                    data = Path(image.local_path).read_bytes()
                if data is None:
                    raise ValueError("data-url mode requires downloaded image bytes")
                image_ref = bytes_to_data_url(data, image.local_path, image.url)

            if image_filter != "none":
                filter_result = call_minimax_image_relevance_filter(
                    image_ref,
                    image,
                    article,
                    api_key=api_key,
                    base_url=base_url,
                    model=model,
                    timeout=timeout,
                    retries=retries,
                    platform_label=platform_label,
                )
                image.filter_usage = filter_result.usage
                image.relevance = parse_relevance_result(filter_result.content)
                if not should_analyze_relevance(image.relevance, relevance_threshold):
                    reason = image.relevance.get("reason") or "拦截器判断该图片与文章知识提取关系不大。"
                    image.skipped_reason = f"图片拦截器跳过：{reason}"
                    continue

            analysis_result = call_minimax_image_analysis(
                image_ref,
                image,
                article,
                api_key=api_key,
                base_url=base_url,
                model=model,
                timeout=timeout,
                retries=retries,
                platform_label=platform_label,
            )
            image.analysis = analysis_result.content
            image.analysis_usage = analysis_result.usage
        except Exception as exc:  # keep batch resumable
            image.error = str(exc)
        finally:
            print(f"[图片] 已处理 {position}/{total}", flush=True)


def image_to_dict(image: ArticleImage) -> dict[str, Any]:
    return dataclasses.asdict(image)


def write_json(article: ArticleData, out_dir: Path) -> Path:
    payload = {
        "source_url": article.source_url,
        "final_url": article.final_url,
        "fetched_at": article.fetched_at,
        "metadata": article.metadata,
        "text_blocks": article.text_blocks,
        "text": article.text,
        "images": [image_to_dict(image) for image in article.images],
        "raw_html_path": article.raw_html_path,
    }
    path = out_dir / "article.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def markdown_escape(value: str) -> str:
    return value.replace("|", "\\|").strip()


def format_usage(usage: dict[str, Any] | None) -> str:
    if not usage:
        return ""
    keys = ("prompt_tokens", "completion_tokens", "total_tokens", "input_tokens", "output_tokens")
    parts = [f"{key}={usage[key]}" for key in keys if key in usage]
    if parts:
        return ", ".join(parts)
    return json.dumps(usage, ensure_ascii=False)


def write_markdown(article: ArticleData, out_dir: Path, *, platform_label: str = "微信公众号") -> Path:
    lines: list[str] = []
    title = str(article.metadata.get("title") or f"{platform_label}文章提取结果")
    lines.append(f"# {title}")
    lines.append("")
    lines.append("| 字段 | 内容 |")
    lines.append("| --- | --- |")
    lines.append(f"| 来源链接 | {markdown_escape(article.final_url)} |")
    for key, label in (
        ("platform", "平台"),
        ("author", "作者"),
        ("account", platform_label),
        ("publish_time", "发布时间"),
        ("summary", "摘要"),
        ("cover", "封面"),
    ):
        value = str(article.metadata.get(key) or "")
        if value:
            lines.append(f"| {label} | {markdown_escape(value)} |")
    lines.append(f"| 抓取时间 | {markdown_escape(article.fetched_at)} |")

    lines.append("")
    lines.append("## 正文")
    lines.append("")
    lines.append(article.text or "_未提取到正文文本。_")

    lines.append("")
    lines.append("## 图片")
    lines.append("")
    if article.images:
        for image in article.images:
            lines.append(f"### 图片 {image.index}")
            lines.append("")
            lines.append(f"- URL: {image.url}")
            if image.local_path:
                lines.append(f"- Local: {image.local_path}")
            if image.alt:
                lines.append(f"- Alt: {image.alt}")
            if image.relevance:
                action = image.relevance.get("suggested_action") or ""
                category = image.relevance.get("category") or ""
                confidence = image.relevance.get("confidence")
                reason = image.relevance.get("reason") or ""
                lines.append(f"- Filter: {action} / {category} / confidence={confidence} / {reason}")
            filter_usage = format_usage(image.filter_usage)
            if filter_usage:
                lines.append(f"- Filter usage: {filter_usage}")
            if image.skipped_reason:
                lines.append("")
                lines.append(f"_跳过详细分析：{image.skipped_reason}_")
            if image.analysis:
                lines.append("")
                lines.append(image.analysis)
            analysis_usage = format_usage(image.analysis_usage)
            if analysis_usage:
                lines.append("")
                lines.append(f"_Analysis usage: {analysis_usage}_")
            if image.error:
                lines.append("")
                lines.append(f"_分析跳过或失败：{image.error}_")
            lines.append("")
    else:
        lines.append("_未发现正文图片。_")

    path = out_dir / "article.md"
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return path


def save_raw_html(html_text: str, out_dir: Path) -> Path:
    path = out_dir / "raw.html"
    path.write_text(html_text, encoding="utf-8")
    return path


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Extract text from a WeChat public article and optionally analyze article images with MiniMax M3.",
    )
    parser.add_argument("url", nargs="?", help="WeChat article URL, for example https://mp.weixin.qq.com/s/...")
    parser.add_argument("--html-file", type=Path, help="Parse a saved HTML file instead of fetching a URL.")
    parser.add_argument("--out-dir", type=Path, default=Path("outputs"), help="Output directory root. Default: outputs")
    parser.add_argument(
        "--analyze-images",
        choices=("auto", "always", "never"),
        default="auto",
        help="Analyze images when MiniMax API key is available. Default: auto",
    )
    parser.add_argument(
        "--max-images",
        type=int,
        default=20,
        help="Maximum images to analyze; use 0 for all images. Default: 20",
    )
    parser.add_argument(
        "--image-filter",
        choices=("relevance", "none"),
        default="relevance",
        help="Run a MiniMax relevance interceptor before detailed image analysis. Default: relevance",
    )
    parser.add_argument(
        "--relevance-threshold",
        type=float,
        default=0.55,
        help="Minimum filter confidence when suggested_action is omitted. Default: 0.55",
    )
    parser.add_argument(
        "--image-input",
        choices=("url", "data-url"),
        default="url",
        help="Send image URL directly, or download and send as data URL. Default: url",
    )
    parser.add_argument("--download-images", action="store_true", help="Download images to the output folder.")
    parser.add_argument("--save-raw-html", action="store_true", help="Save fetched or loaded HTML beside outputs.")
    parser.add_argument("--timeout", type=int, default=30, help="Network timeout seconds. Default: 30")
    parser.add_argument("--retries", type=int, default=3, help="Network retries for 429/5xx/errors. Default: 3")
    parser.add_argument("--max-image-mb", type=float, default=8.0, help="Max image download size in MB. Default: 8")
    parser.add_argument("--api-key", help="MiniMax API key. Prefer MINIMAX_API_KEY or .env instead.")
    parser.add_argument(
        "--minimax-base-url",
        default=os.environ.get("MINIMAX_BASE_URL", "https://api.minimax.chat/v1"),
        help="MiniMax OpenAI-compatible base URL. Default: https://api.minimax.chat/v1",
    )
    parser.add_argument(
        "--model",
        default=os.environ.get("MINIMAX_MODEL", "MiniMax-M3"),
        help="MiniMax model for image analysis. Default: MiniMax-M3",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    # 统一项目使用 config.env；主项目中的 .env 是虚拟环境目录。
    load_env_file(Path(__file__).resolve().parent / "config.env")
    args = parse_args(argv or sys.argv[1:])

    if not args.url and not args.html_file:
        raise SystemExit("Provide a WeChat article URL or --html-file.")

    source_url = args.url or str(args.html_file)
    if args.html_file:
        html_text = args.html_file.read_text(encoding="utf-8")
        final_url = args.url or args.html_file.resolve().as_uri()
    else:
        html_text, final_url = fetch_html(args.url, args.timeout, args.retries)

    article = parse_article(html_text, source_url, final_url)
    out_dir = output_dir_for(article, args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.save_raw_html:
        article.raw_html_path = str(save_raw_html(html_text, out_dir))

    api_key = args.api_key or os.environ.get("MINIMAX_API_KEY", "")
    analyze_mode = "never" if args.analyze_images == "never" else "always"
    if args.analyze_images == "auto" and not api_key:
        analyze_mode = "never"

    analyze_images(
        article,
        mode=analyze_mode,
        api_key=api_key,
        base_url=args.minimax_base_url,
        model=args.model,
        max_images=max(0, args.max_images),
        image_filter=args.image_filter,
        relevance_threshold=args.relevance_threshold,
        image_input=args.image_input,
        download_images=args.download_images,
        out_dir=out_dir,
        timeout=args.timeout,
        retries=args.retries,
        max_image_bytes=int(args.max_image_mb * 1024 * 1024),
    )

    json_path = write_json(article, out_dir)
    md_path = write_markdown(article, out_dir)
    print(f"Markdown: {md_path}")
    print(f"JSON: {json_path}")
    print(f"Text blocks: {len(article.text_blocks)}")
    print(f"Images: {len(article.images)}")
    analyzed = sum(1 for image in article.images if image.analysis)
    skipped = sum(1 for image in article.images if image.skipped_reason)
    if analyzed:
        print(f"Images analyzed: {analyzed}")
    if skipped:
        print(f"Images skipped by filter: {skipped}")
    elif args.analyze_images != "never" and article.images and not api_key:
        print("Images not analyzed: MINIMAX_API_KEY is not set.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
