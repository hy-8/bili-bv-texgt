"""统一入口的来源识别与分享链接清洗。"""

from __future__ import annotations

import re
from urllib.parse import urlparse


URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
BV_RE = re.compile(r"(?:^|\b)(BV[A-Za-z0-9]+)(?:\b|$)", re.IGNORECASE)


def extract_first_url(value: str) -> str:
    """从“复制口令 + 链接”这类分享文本中取出第一个 URL。"""
    match = URL_RE.search((value or "").strip())
    if not match:
        return ""
    return match.group(0).rstrip(".,;:!?)]}>，。；：！？）】》")


def detect_source(value: str) -> str:
    """返回 wechat / woshipm / douyin / bilibili / unknown。"""
    raw = (value or "").strip()
    url = extract_first_url(raw)
    host = urlparse(url).hostname.lower() if url and urlparse(url).hostname else ""

    if host == "mp.weixin.qq.com" or host.endswith(".mp.weixin.qq.com"):
        return "wechat"
    if host == "woshipm.com" or host.endswith(".woshipm.com"):
        return "woshipm"
    if host == "douyin.com" or host.endswith(".douyin.com") or host.endswith(".iesdouyin.com"):
        return "douyin"
    if host in {"b23.tv", "bilibili.com", "www.bilibili.com", "m.bilibili.com"} or host.endswith(".bilibili.com"):
        return "bilibili"
    if BV_RE.search(raw):
        return "bilibili"
    return "unknown"
