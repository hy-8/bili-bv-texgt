#!/usr/bin/env python3
"""Extract text and optional image descriptions from Woshipm articles."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

try:
    import requests
except ImportError as exc:  # pragma: no cover - startup guard
    raise SystemExit("Missing dependency: requests. Install with: pip install requests") from exc

try:
    from bs4 import BeautifulSoup, Comment, Tag
except ImportError as exc:  # pragma: no cover - startup guard
    raise SystemExit("Missing dependency: beautifulsoup4. Install with: pip install beautifulsoup4") from exc

from config import get_config
from wechat_article_extractor import (
    ArticleData,
    analyze_images,
    extract_images,
    extract_text_blocks,
    load_env_file,
    meta_content,
    normalize_space,
    output_dir_for,
    request_with_retries,
    save_raw_html,
    write_json,
    write_markdown,
)


PLATFORM_LABEL = "人人都是产品经理"

WOSHIPM_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/125.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.7",
    "Referer": "https://www.woshipm.com/",
}

SKIP_TAGS = {"script", "style", "noscript", "svg", "canvas", "iframe", "video", "audio"}


def fetch_html(url: str, timeout: int, retries: int) -> tuple[str, str]:
    session = requests.Session()
    response = request_with_retries(
        session,
        "GET",
        url,
        headers=WOSHIPM_HEADERS,
        timeout=timeout,
        retries=retries,
    )
    response.raise_for_status()
    if not response.encoding or response.encoding.lower() == "iso-8859-1":
        response.encoding = response.apparent_encoding or "utf-8"
    return response.text, response.url


def find_content_container(soup: BeautifulSoup) -> Tag:
    for selector in (".article--content.grap", ".article--content", ".main-content .container", ".main-content"):
        node = soup.select_one(selector)
        if isinstance(node, Tag):
            return node
    body = soup.body
    if isinstance(body, Tag):
        return body
    raise ValueError("No Woshipm article content container found in HTML")


def clean_content(container: Tag) -> None:
    for node in list(container.find_all(SKIP_TAGS)):
        node.decompose()
    for comment in list(container.find_all(string=lambda text: isinstance(text, Comment))):
        comment.extract()


def _jsonld_publish_time(html_text: str) -> str:
    for match in re.finditer(
        r"<script[^>]+type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>",
        html_text,
        flags=re.IGNORECASE | re.DOTALL,
    ):
        try:
            data = json.loads(match.group(1).strip())
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and data.get("datePublished"):
            return normalize_space(str(data["datePublished"]))
    return ""


def parse_publish_time(html_text: str, soup: BeautifulSoup) -> str:
    value = _jsonld_publish_time(html_text)
    if value:
        return value
    time_tag = soup.select_one("time")
    if time_tag:
        value = normalize_space(time_tag.get("datetime") or time_tag.get_text(" ", strip=True))
        if value:
            return value
    return ""


def extract_metadata(html_text: str, soup: BeautifulSoup, final_url: str) -> dict[str, Any]:
    title = (
        normalize_space(soup.select_one(".article--title").get_text(" ", strip=True))
        if soup.select_one(".article--title")
        else ""
    )
    title = title or meta_content(soup, 'meta[property="og:title"]', 'meta[name="twitter:title"]')
    author_node = soup.select_one(".author a") or soup.select_one(".author")
    author = normalize_space(author_node.get_text(" ", strip=True)) if author_node else ""
    summary = meta_content(soup, 'meta[name="description"]', 'meta[property="og:description"]')
    cover = meta_content(soup, 'meta[property="og:image"]', 'meta[name="twitter:image"]')
    path_parts = [part for part in urlparse(final_url).path.split("/") if part]
    category = path_parts[0] if path_parts else ""

    return {
        "platform": PLATFORM_LABEL,
        "title": title,
        "author": author,
        "publish_time": parse_publish_time(html_text, soup),
        "summary": summary,
        "cover": cover,
        "category": category,
    }


def parse_article(html_text: str, source_url: str, final_url: str) -> ArticleData:
    soup = BeautifulSoup(html_text, "html.parser")
    container = find_content_container(soup)
    clean_content(container)
    metadata = extract_metadata(html_text, soup, final_url or source_url)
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


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Extract text from a Woshipm article and optionally analyze images with MiniMax.",
    )
    parser.add_argument("url", nargs="?", help="Woshipm article URL, for example https://www.woshipm.com/evaluating/6437903.html")
    parser.add_argument("--html-file", type=Path, help="Parse a saved HTML file instead of fetching a URL.")
    parser.add_argument("--out-dir", type=Path, help="Output directory root. Defaults to outputs/人人都是产品经理")
    parser.add_argument(
        "--analyze-images",
        choices=("auto", "always", "never"),
        default="auto",
        help="Analyze images when MiniMax API key is available. Default: auto",
    )
    parser.add_argument(
        "--max-images",
        type=int,
        default=0,
        help="Maximum images to analyze; use 0 for all images. Default: 0",
    )
    parser.add_argument(
        "--image-filter",
        choices=("relevance", "none"),
        default="none",
        help="Run a MiniMax relevance interceptor before detailed analysis. Default: none",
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
    load_env_file(Path(__file__).resolve().parent / "config.env")
    args = parse_args(argv or sys.argv[1:])

    if not args.url and not args.html_file:
        raise SystemExit("Provide a Woshipm article URL or --html-file.")

    source_url = args.url or str(args.html_file)
    if args.html_file:
        html_text = args.html_file.read_text(encoding="utf-8")
        final_url = args.url or args.html_file.resolve().as_uri()
    else:
        html_text, final_url = fetch_html(args.url, args.timeout, args.retries)

    article = parse_article(html_text, source_url, final_url)
    out_dir = args.out_dir or Path(get_config()["WOSHIPM_OUTPUT_DIR"])
    out_dir = output_dir_for(article, out_dir)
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
        platform_label=PLATFORM_LABEL,
    )

    json_path = write_json(article, out_dir)
    md_path = write_markdown(article, out_dir, platform_label=PLATFORM_LABEL)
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
