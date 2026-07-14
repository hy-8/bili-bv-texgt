"""抖音发布文案提取，必要时复用现有视频下载与 Whisper 转写流程。"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import unquote, urlparse

import requests
from bs4 import BeautifulSoup

from config import get_config
from source_detector import extract_first_url
from wechat_article_extractor import load_env_file, normalize_space, request_with_retries, safe_slug


DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.7",
}
MOBILE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9",
}
GENERIC_CAPTIONS = {
    "抖音",
    "抖音短视频",
    "抖音-记录美好生活",
    "抖音，记录美好生活",
    "记录美好生活",
}


class _QuietYDLLogger:
    """让 yt-dlp 的错误进入异常，而不是先向终端重复打印。"""

    def debug(self, message: str) -> None:
        pass

    def warning(self, message: str) -> None:
        pass

    def error(self, message: str) -> None:
        pass


class DouyinExtractionError(RuntimeError):
    """抖音链接既无法读取元数据，也无法从页面中恢复时抛出。"""


@dataclass
class DouyinInfo:
    source_url: str
    final_url: str
    video_id: str = ""
    caption: str = ""
    title: str = ""
    uploader: str = ""
    uploader_id: str = ""
    duration: float | None = None
    timestamp: int | None = None
    tags: list[str] = field(default_factory=list)
    thumbnail: str = ""
    extractor: str = ""
    fetched_at: str = field(default_factory=lambda: datetime.now().astimezone().isoformat(timespec="seconds"))

    @property
    def publish_time(self) -> str:
        if not self.timestamp:
            return ""
        return datetime.fromtimestamp(self.timestamp).astimezone().isoformat(timespec="seconds")


@dataclass
class DouyinResult:
    info: DouyinInfo
    text_path: Path
    json_path: Path
    transcript: str = ""
    video_dir: str = ""
    warnings: list[str] = field(default_factory=list)


def normalize_douyin_url(value: str) -> str:
    url = extract_first_url(value) or (value or "").strip()
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in {"http", "https"} or not (
        host == "douyin.com" or host.endswith(".douyin.com") or host.endswith(".iesdouyin.com")
    ):
        raise ValueError("不是有效的抖音链接，请粘贴包含 douyin.com 的分享链接或分享口令。")
    return url


def _walk_json(value: Any) -> Iterator[dict[str, Any]]:
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk_json(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_json(child)


def _decode_json_string(value: str) -> str:
    try:
        return json.loads(f'"{value}"')
    except (json.JSONDecodeError, TypeError):
        return html.unescape(value.replace(r"\/", "/"))


def _candidate_from_dict(data: dict[str, Any]) -> dict[str, Any] | None:
    aweme = data.get("aweme_detail") or data.get("awemeDetail") or data.get("itemStruct")
    if isinstance(aweme, dict):
        data = aweme
    caption = normalize_space(str(data.get("desc") or data.get("description") or ""))
    video_id = str(data.get("aweme_id") or data.get("awemeId") or data.get("itemId") or data.get("id") or "")
    author = data.get("author") if isinstance(data.get("author"), dict) else {}
    if not caption and not video_id:
        return None
    return {
        "caption": caption,
        "video_id": video_id,
        "uploader": normalize_space(str(author.get("nickname") or data.get("nickname") or "")),
        "uploader_id": str(author.get("unique_id") or author.get("uid") or data.get("author_id") or ""),
        "timestamp": data.get("create_time") or data.get("createTime"),
        "duration": (data.get("video") or {}).get("duration") if isinstance(data.get("video"), dict) else data.get("duration"),
    }


def extract_from_html(html_text: str, source_url: str, final_url: str) -> DouyinInfo:
    """从抖音落地页恢复文案；此路径不需要下载视频。"""
    soup = BeautifulSoup(html_text, "html.parser")
    best: dict[str, Any] = {}

    for script in soup.find_all("script"):
        raw = script.string or script.get_text("", strip=False)
        if not raw:
            continue
        candidates = [raw]
        if script.get("id") == "RENDER_DATA":
            candidates.insert(0, unquote(raw))
        if "window._ROUTER_DATA" in raw:
            candidates.insert(0, raw[raw.find("{") :].rstrip(" ;\r\n"))
        for candidate in candidates:
            candidate = html.unescape(candidate.strip())
            if not candidate.startswith(("{", "[")):
                continue
            try:
                payload = json.loads(candidate)
            except json.JSONDecodeError:
                continue
            for item in _walk_json(payload):
                parsed = _candidate_from_dict(item)
                if parsed and len(parsed.get("caption", "")) > len(best.get("caption", "")):
                    best = parsed

    if not best.get("caption"):
        matches = re.findall(r'["\']desc["\']\s*:\s*["\']((?:\\.|[^"\'])*)["\']', html_text)
        if matches:
            best["caption"] = max((_decode_json_string(item) for item in matches), key=len)

    def meta(*selectors: str) -> str:
        for selector in selectors:
            tag = soup.select_one(selector)
            if tag and tag.get("content"):
                return normalize_space(str(tag.get("content")))
        return ""

    og_title = meta('meta[property="og:title"]', 'meta[name="twitter:title"]')
    og_description = meta('meta[property="og:description"]', 'meta[name="description"]')
    caption = normalize_space(str(best.get("caption") or og_description or og_title))
    id_match = re.search(r"/(?:video|note)/(\d+)", final_url) or re.search(r"/(?:video|note)/(\d+)", source_url)
    video_id = str(best.get("video_id") or (id_match.group(1) if id_match else ""))
    timestamp = best.get("timestamp")
    try:
        timestamp = int(timestamp) if timestamp else None
    except (TypeError, ValueError):
        timestamp = None
    duration = best.get("duration")
    try:
        duration = float(duration) / 1000 if duration and float(duration) > 10000 else float(duration) if duration else None
    except (TypeError, ValueError):
        duration = None

    return DouyinInfo(
        source_url=source_url,
        final_url=final_url,
        video_id=video_id,
        caption=caption,
        title=og_title or caption,
        uploader=str(best.get("uploader") or ""),
        uploader_id=str(best.get("uploader_id") or ""),
        duration=duration,
        timestamp=timestamp,
        tags=re.findall(r"#([^#\s]+)", caption),
        thumbnail=meta('meta[property="og:image"]'),
        extractor="douyin-webpage",
    )


def resolve_share_page(
    url: str,
    timeout: int,
    retries: int,
    headers: dict[str, str] | None = None,
) -> tuple[str, str]:
    session = requests.Session()
    response = request_with_retries(
        session,
        "GET",
        url,
        headers=headers or DEFAULT_HEADERS,
        timeout=timeout,
        retries=retries,
        allow_redirects=True,
    )
    response.raise_for_status()
    response.encoding = response.apparent_encoding or response.encoding
    return response.text, response.url


def _cookie_options() -> dict[str, Any]:
    options: dict[str, Any] = {}
    root = Path(__file__).resolve().parent
    cookie_file = root / "douyin_cookies.txt"
    shared_cookie_file = root / "cookies.txt"
    config = get_config()
    browser = str(config.get("DOUYIN_BROWSER_COOKIES") or os.environ.get("DOUYIN_BROWSER_COOKIES", "")).strip()
    raw_cookie = str(config.get("DOUYIN_COOKIE") or os.environ.get("DOUYIN_COOKIE", "")).strip()
    if browser:
        options["cookiesfrombrowser"] = (browser,)
    elif cookie_file.exists():
        options["cookiefile"] = str(cookie_file)
    elif shared_cookie_file.exists():
        options["cookiefile"] = str(shared_cookie_file)
    elif raw_cookie:
        options["http_headers"] = {**DEFAULT_HEADERS, "Cookie": raw_cookie}
    return options


def _first_info(info: dict[str, Any]) -> dict[str, Any]:
    entries = info.get("entries")
    if entries:
        return next((item for item in entries if item), info)
    return info


def extract_with_ytdlp(url: str) -> DouyinInfo:
    import yt_dlp

    options: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": True,
        "http_headers": DEFAULT_HEADERS,
        "logger": _QuietYDLLogger(),
    }
    cookie_options = _cookie_options()
    if "http_headers" in cookie_options:
        options["http_headers"] = cookie_options.pop("http_headers")
    options.update(cookie_options)
    with yt_dlp.YoutubeDL(options) as ydl:
        raw = _first_info(ydl.extract_info(url, download=False))

    tags = raw.get("tags") or raw.get("hashtags") or []
    if isinstance(tags, str):
        tags = [tags]
    caption = normalize_space(str(raw.get("description") or raw.get("fulltitle") or raw.get("title") or ""))
    return DouyinInfo(
        source_url=url,
        final_url=str(raw.get("webpage_url") or raw.get("original_url") or url),
        video_id=str(raw.get("id") or raw.get("display_id") or ""),
        caption=caption,
        title=normalize_space(str(raw.get("title") or caption)),
        uploader=normalize_space(str(raw.get("uploader") or raw.get("channel") or "")),
        uploader_id=str(raw.get("uploader_id") or raw.get("channel_id") or ""),
        duration=float(raw["duration"]) if raw.get("duration") is not None else None,
        timestamp=int(raw["timestamp"]) if raw.get("timestamp") else None,
        tags=[normalize_space(str(tag)) for tag in tags if normalize_space(str(tag))],
        thumbnail=str(raw.get("thumbnail") or ""),
        extractor=str(raw.get("extractor_key") or raw.get("extractor") or "yt-dlp"),
    )


def _merge_info(primary: DouyinInfo, fallback: DouyinInfo) -> DouyinInfo:
    for field_name in ("video_id", "caption", "title", "uploader", "uploader_id", "duration", "timestamp", "thumbnail"):
        if not getattr(primary, field_name):
            setattr(primary, field_name, getattr(fallback, field_name))
    if not primary.tags:
        primary.tags = fallback.tags
    if not primary.final_url:
        primary.final_url = fallback.final_url
    return primary


def has_meaningful_caption(value: str) -> bool:
    normalized = normalize_space(value).strip(" -_｜|")
    return bool(normalized and normalized.lower() not in {item.lower() for item in GENERIC_CAPTIONS})


def extract_douyin_info(value: str, timeout: int = 30, retries: int = 3) -> tuple[DouyinInfo, list[str]]:
    source_url = normalize_douyin_url(value)
    warnings: list[str] = []
    html_info: DouyinInfo | None = None
    final_url = source_url
    try:
        html_text, final_url = resolve_share_page(source_url, timeout, retries)
        html_info = extract_from_html(html_text, source_url, final_url)
        # PC 落地页常只有反爬脚本；公开的移动分享页通常仍含发布文案。
        if not has_meaningful_caption(html_info.caption) and html_info.video_id:
            mobile_url = f"https://www.iesdouyin.com/share/video/{html_info.video_id}/"
            mobile_html, mobile_final_url = resolve_share_page(
                mobile_url,
                timeout,
                retries,
                headers=MOBILE_HEADERS,
            )
            mobile_info = extract_from_html(mobile_html, source_url, mobile_final_url)
            mobile_info.final_url = final_url
            html_info = _merge_info(mobile_info, html_info)
    except Exception as exc:
        warnings.append(f"网页直读失败：{exc}")

    # 已从公开分享页拿到发布文案时，不再调用 yt-dlp，也就不需要视频 Cookie。
    if html_info and has_meaningful_caption(html_info.caption):
        return html_info, warnings

    ytdlp_info: DouyinInfo | None = None
    try:
        ytdlp_info = extract_with_ytdlp(final_url)
        ytdlp_info.source_url = source_url
    except Exception as exc:
        warnings.append(f"yt-dlp 元数据读取失败：{exc}")

    if ytdlp_info and html_info:
        return _merge_info(ytdlp_info, html_info), warnings
    if ytdlp_info:
        return ytdlp_info, warnings
    if html_info and (has_meaningful_caption(html_info.caption) or html_info.video_id):
        return html_info, warnings
    details = "；".join(warnings) or "页面没有返回可识别的数据"
    raise DouyinExtractionError(
        f"无法读取这个抖音链接：{details}。可在浏览器登录抖音后导出 douyin_cookies.txt，再重试。"
    )


def _output_stem(info: DouyinInfo) -> str:
    base = safe_slug(info.caption or info.title or info.video_id or "douyin", "douyin")[:48]
    # Windows 终端常使用 GBK，文件名去掉 emoji 等控制台无法显示的字符。
    base = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", base).strip("-_.") or "douyin"
    suffix = f"_{info.video_id}" if info.video_id and info.video_id not in base else ""
    return f"{time.strftime('%Y%m%d_%H%M%S')}_{base}{suffix}"


def write_outputs(
    info: DouyinInfo,
    out_dir: Path,
    *,
    transcript: str = "",
    video_dir: str = "",
    warnings: list[str] | None = None,
) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = _output_stem(info)
    text_path = out_dir / f"{stem}.txt"
    json_path = out_dir / f"{stem}.json"

    lines = ["抖音发布文案", "", info.caption or "（未能读取发布文案）"]
    if transcript:
        lines.extend(["", "语音转写", "", transcript])
    lines.extend(["", "---", f"作者：{info.uploader or '未知'}"])
    if info.publish_time:
        lines.append(f"发布时间：{info.publish_time}")
    if info.duration is not None:
        lines.append(f"时长：{info.duration:g} 秒")
    if info.tags:
        lines.append("标签：" + " ".join(f"#{tag.lstrip('#')}" for tag in info.tags))
    lines.append(f"来源：{info.final_url or info.source_url}")
    if warnings:
        lines.extend(["", "提示：" + "；".join(warnings)])
    text_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")

    payload = asdict(info)
    payload.update({
        "publish_time": info.publish_time,
        "transcript": transcript,
        "video_dir": video_dir,
        "warnings": warnings or [],
    })
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return text_path, json_path


def download_douyin_video(info: DouyinInfo, video_root: Path) -> str:
    import yt_dlp
    from downloader import _download_progress_hook, _find_ffmpeg_location

    identity = safe_slug(info.video_id or info.title or "douyin", "douyin")
    output_dir = video_root / "抖音" / identity
    output_dir.mkdir(parents=True, exist_ok=True)
    options: dict[str, Any] = {
        "outtmpl": str(output_dir / "%(title).80B-%(id)s.%(ext)s"),
        "format": "bestvideo+bestaudio/best",
        "merge_output_format": "mp4",
        "noplaylist": True,
        "retries": 5,
        "fragment_retries": 10,
        "nopart": True,
        "progress_hooks": [_download_progress_hook],
        "http_headers": DEFAULT_HEADERS,
    }
    cookie_options = _cookie_options()
    if "http_headers" in cookie_options:
        options["http_headers"] = cookie_options.pop("http_headers")
    options.update(cookie_options)
    ffmpeg_location = _find_ffmpeg_location()
    if ffmpeg_location:
        options["ffmpeg_location"] = ffmpeg_location
    with yt_dlp.YoutubeDL(options) as ydl:
        ydl.extract_info(info.final_url or info.source_url, download=True)
    return str(output_dir)


def transcribe_douyin_video(video_dir: str, info: DouyinInfo, model: str | None, prompt: str | None) -> str:
    from audio_processor import process_audio
    from transcriber import load_model, transcribe_directory

    output_name = safe_slug(info.video_id or info.title or "douyin", "douyin")
    slice_dir = process_audio(video_dir, f"douyin_{output_name}")
    load_model(model)
    return transcribe_directory(
        slice_dir,
        language="zh",
        prompt=prompt or f"以下是抖音视频中的普通话。这条视频的主题是：{info.caption or info.title}",
    )


def extract_douyin(
    value: str,
    *,
    out_dir: Path,
    video_root: Path,
    mode: str = "auto",
    model: str | None = None,
    prompt: str | None = None,
    timeout: int = 30,
    retries: int = 3,
) -> DouyinResult:
    info, warnings = extract_douyin_info(value, timeout=timeout, retries=retries)
    transcript = ""
    video_dir = ""
    should_transcribe = mode == "transcribe" or (mode == "auto" and not has_meaningful_caption(info.caption))
    if should_transcribe:
        try:
            video_dir = download_douyin_video(info, video_root)
            transcript = transcribe_douyin_video(video_dir, info, model, prompt)
        except Exception as exc:
            warnings.append(f"视频下载或语音转写失败：{exc}")

    text_path, json_path = write_outputs(
        info,
        out_dir,
        transcript=transcript,
        video_dir=video_dir,
        warnings=warnings,
    )
    if not has_meaningful_caption(info.caption) and not transcript:
        raise DouyinExtractionError(
            f"已识别视频 {info.video_id or ''}，但没有取得发布文案，视频下载/转写也未成功。"
            f"诊断信息已保存到 {text_path}。请配置最新的 douyin_cookies.txt 后重试。"
        )
    return DouyinResult(info, text_path, json_path, transcript, video_dir, warnings)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="提取抖音发布文案，必要时下载视频并语音转写。")
    parser.add_argument("url", help="抖音链接或包含链接的分享文本")
    parser.add_argument("--out-dir", type=Path, default=Path("outputs") / "抖音")
    parser.add_argument("--video-dir", type=Path, default=Path("downloads") / "video")
    parser.add_argument("--mode", choices=("auto", "caption", "transcribe"), default="auto")
    parser.add_argument("--model", help="Whisper 模型")
    parser.add_argument("--prompt", help="Whisper 提示词")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    load_env_file(Path(__file__).resolve().parent / "config.env")
    args = parse_args(argv or sys.argv[1:])
    result = extract_douyin(
        args.url,
        out_dir=args.out_dir,
        video_root=args.video_dir,
        mode=args.mode,
        model=args.model,
        prompt=args.prompt,
    )
    print(f"文案：{result.text_path}")
    print(f"JSON：{result.json_path}")
    if result.video_dir:
        print(f"视频：{result.video_dir}")
    for warning in result.warnings:
        print(f"[提示] {warning}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
