"""
bili2text-new 主程序

B站视频下载与文案提取工具

用法:
    # 激活虚拟环境后
    python main.py BV1xx411c7mD
    python main.py BV1xx411c7mD --pages 1,3
    python main.py BV1xx411c7mD --model medium
    python main.py --info BV1xx411c7mD
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

from config import get_config, reset_config
from source_detector import detect_source, extract_first_url


def _configure_console() -> None:
    """Windows 非 UTF-8 终端遇到 emoji 时用替代字符显示，避免流程崩溃。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            reconfigure(errors="replace")


_configure_console()


def check_ffmpeg():
    """检查 ffmpeg 是否可用"""
    try:
        from audio_processor import _find_ffmpeg
        ffmpeg = _find_ffmpeg()
        print(f"[环境] ffmpeg: {ffmpeg}")
        return True
    except FileNotFoundError as e:
        print(f"[错误] {e}")
        return False


def cmd_info(args):
    """查询视频信息"""
    from downloader import get_video_info

    info = get_video_info(args.bv)
    print(f"\n{'='*50}")
    print(f"  标题: {info['title']}")
    print(f"  UP主: {info['uploader']}")
    print(f"  时长: {info['duration']:.0f} 秒 ({info['duration']/60:.1f} 分钟)")
    print(f"  分P数: {info['pages']}")
    if info['description']:
        desc = info['description'][:200]
        print(f"  简介: {desc}{'...' if len(info['description']) > 200 else ''}")
    print(f"{'='*50}")


def cmd_download(args):
    """仅下载视频"""
    from downloader import download_video, download_all_pages

    if args.page:
        # 下载指定分P
        for p in args.page:
            download_video(args.bv, page=p)
    else:
        download_all_pages(args.bv)


def cmd_transcribe(args):
    """仅转录音频（从已有的视频目录）"""
    from audio_processor import process_audio
    from transcriber import load_model, transcribe_and_save

    config = get_config()
    video_dir = args.transcribe

    if not os.path.isdir(video_dir):
        print(f"[错误] 目录不存在: {video_dir}")
        sys.exit(1)

    model_name = args.model or config.get("WHISPER_MODEL", "large-v3")
    load_model(model_name)

    output_name = os.path.basename(video_dir)
    slice_dir = process_audio(video_dir, output_name)

    prompt = args.prompt or "以下是普通话的句子。"
    output_path = transcribe_and_save(slice_dir, output_name, prompt=prompt)
    print(f"\n[完成] 文案保存到: {output_path}")


def cmd_subtitle(args):
    """直接获取视频字幕（不下载视频）"""
    from subtitle_fetcher import fetch_subtitles, save_subtitles

    bv = _normalize_bv(args.bv)
    print(f"[字幕] 正在获取 {bv} 的字幕...")

    try:
        sub_data = fetch_subtitles(bv)
    except Exception as e:
        print(f"[错误] 获取字幕失败: {e}")
        sys.exit(1)

    if not sub_data["has_subtitle"]:
        print("[提示] 该视频没有字幕，需要下载视频进行语音识别")
        print("       请去掉 --subtitle 参数重新运行")
        sys.exit(1)

    output_path = save_subtitles(sub_data, bv)
    print(f"\n{'='*50}")
    print(f"文案已保存到: {output_path}")

    with open(output_path, "r", encoding="utf-8") as f:
        content = f.read()
        if content.strip():
            print(f"\n--- 文案预览 ---")
            print(content[:500])
            if len(content) > 500:
                print("...(更多内容请查看文件)")
    print(f"{'='*50}")


def cmd_local(args):
    """处理本地视频文件"""
    from local_video import process_local_video

    video_path = args.local
    model_name = args.model
    language = args.lang

    if not os.path.isfile(video_path):
        print(f"[错误] 视频文件不存在: {video_path}")
        sys.exit(1)

    try:
        output_path = process_local_video(
            video_path,
            model_name=model_name,
            language=language,
        )
        if output_path:
            print(f"\n{'='*50}")
            print(f"文案已保存到: {output_path}")

            with open(output_path, "r", encoding="utf-8") as f:
                content = f.read()
                if content.strip():
                    print(f"\n--- 文案预览 ---")
                    print(content[:500])
                    if len(content) > 500:
                        print("...(更多内容请查看文件)")
            print(f"{'='*50}")
    except Exception as e:
        print(f"[错误] {e}")
        sys.exit(1)


def cmd_wechat(args):
    """提取微信公众号正文、元信息与图片信息。"""
    from wechat_article_extractor import main as wechat_main

    config = get_config()
    url = extract_first_url(args.bv) or args.bv
    max_images = getattr(args, "max_images", None)
    if max_images is None:
        max_images = 20
    image_filter = getattr(args, "image_filter", None) or "relevance"
    command = [
        url,
        "--out-dir", str(config["WECHAT_OUTPUT_DIR"]),
        "--analyze-images", getattr(args, "analyze_images", "auto"),
        "--max-images", str(max_images),
        "--image-filter", image_filter,
        "--image-input", getattr(args, "image_input", "url"),
    ]
    if getattr(args, "download_images", False):
        command.append("--download-images")
    if getattr(args, "save_raw_html", False):
        command.append("--save-raw-html")

    print("[公众号] 正在提取正文和图片信息...")
    return wechat_main(command)


def cmd_woshipm(args):
    """提取人人都是产品经理文章正文、元信息与图片信息。"""
    from woshipm_extractor import main as woshipm_main

    config = get_config()
    url = extract_first_url(args.bv) or args.bv
    max_images = getattr(args, "max_images", None)
    if max_images is None:
        max_images = 0
    image_filter = getattr(args, "image_filter", None) or "none"
    command = [
        url,
        "--out-dir", str(config["WOSHIPM_OUTPUT_DIR"]),
        "--analyze-images", getattr(args, "analyze_images", "auto"),
        "--max-images", str(max_images),
        "--image-filter", image_filter,
        "--image-input", getattr(args, "image_input", "url"),
    ]
    if getattr(args, "download_images", False):
        command.append("--download-images")
    if getattr(args, "save_raw_html", False):
        command.append("--save-raw-html")

    print("[人人都是产品经理] 正在提取正文和图片信息...")
    return woshipm_main(command)


def cmd_douyin(args):
    """下载抖音视频并转写视频中实际说出的内容。"""
    from douyin_extractor import extract_douyin

    config = get_config()
    result = extract_douyin(
        args.bv,
        out_dir=Path(config["DOUYIN_OUTPUT_DIR"]),
        video_root=Path(config["VIDEO_DIR"]),
        mode=getattr(args, "douyin_mode", "auto"),
        model=getattr(args, "model", None),
        prompt=getattr(args, "prompt", None),
    )
    print(f"\n{'='*50}")
    print(f"抖音文案已保存到: {result.text_path}")
    print(f"结构化信息已保存到: {result.json_path}")
    if result.video_dir:
        print(f"视频已保存到: {result.video_dir}")
    for warning in result.warnings:
        print(f"[提示] {warning}")
    print(f"{'='*50}")
    return result


def _dispatch_web_source(args) -> bool:
    """统一入口路由公众号、人人都是产品经理和抖音；B站继续走原流程。"""
    source = detect_source(args.bv or "")
    if source == "wechat":
        cmd_wechat(args)
        return True
    if source == "woshipm":
        cmd_woshipm(args)
        return True
    if source == "douyin":
        cmd_douyin(args)
        return True
    if source == "unknown" and extract_first_url(args.bv or ""):
        raise ValueError("暂不支持这个链接。目前支持 B站、微信公众号、人人都是产品经理和抖音链接。")
    return False


def cmd_full(args):
    """完整流程：自动识别 BV号/本地视频 → 提取文案"""
    from downloader import download_video, download_all_pages, get_video_info
    from audio_processor import process_audio
    from transcriber import load_model, transcribe_and_save
    from subtitle_fetcher import fetch_subtitles, save_subtitles

    # 自动识别：检查输入是否为本地文件路径
    bv_input = args.bv.strip('"').strip("'")
    if os.path.isfile(bv_input):
        print(f"[识别] 检测到本地视频文件，切换到本地处理流程")
        args.local = bv_input
        cmd_local(args)
        return

    config = get_config()

    # 1. 获取视频信息
    print("\n[步骤 1/4] 获取视频信息...")
    info = get_video_info(args.bv)
    print(f"  标题: {info['title']}")
    print(f"  分P数: {info['pages']}")

    # 2. 下载视频
    print(f"\n[步骤 2/4] 下载视频...")
    video_dirs = []
    try:
        if args.page:
            for p in args.page:
                path = download_video(args.bv, page=p)
                video_dirs.append(path)
        else:
            video_dirs = download_all_pages(args.bv)
    except Exception as e:
        error_msg = str(e)
        print(f"\n[错误] 下载失败: {error_msg}")

        # 尝试字幕兜底
        print(f"\n[字幕] 正在检查视频字幕...")
        try:
            sub_data = fetch_subtitles(args.bv)
            if sub_data["has_subtitle"]:
                print(f"[字幕] 发现字幕！直接获取文案...")
                bv_clean = _normalize_bv(args.bv)
                output_path = save_subtitles(sub_data, bv_clean)
                print(f"\n{'='*50}")
                print(f"文案已保存到: {output_path}")
                print(f"{'='*50}")
                return
        except Exception:
            pass

        print(f"\n[提示] 该视频需要登录才能下载，且无可用字幕。")
        print(f"  请导出 Cookie 后重试（参见 README）")
        sys.exit(1)

    # 3. 加载 Whisper 模型
    print(f"\n[步骤 3/4] 加载语音识别模型...")
    model_name = args.model or config.get("WHISPER_MODEL", "large-v3")
    load_model(model_name)

    # 4. 处理每个视频
    print(f"\n[步骤 4/4] 提取音频并转录...")
    prompt = args.prompt or f"以下是普通话的句子。这是一个关于{info['title']}的视频。"
    results = []

    video_dirs = _unique_paths(video_dirs)
    bv = _normalize_bv(args.bv)

    for idx, video_dir in enumerate(video_dirs):
        output_name = bv if len(video_dirs) == 1 else f"{bv}_part{idx+1}"

        print(f"\n--- 处理 {idx+1}/{len(video_dirs)}: {output_name} ---")

        slice_dir = process_audio(video_dir, output_name)
        output_path = transcribe_and_save(slice_dir, output_name, language="zh", prompt=prompt)
        results.append(output_path)

    print(f"\n{'='*50}")
    print(f"全部完成！共生成 {len(results)} 个文案文件：")
    for path in results:
        print(f"  → {path}")
    print(f"{'='*50}")


def _interactive_local(video_path: str, cached_model=None):
    """交互模式下处理本地视频"""
    from local_video import process_local_video
    from transcriber import load_model

    video_name = os.path.basename(video_path)
    print(f"\n[本地视频] {video_name}")

    # 语言选择
    print(f"\n语言提示（可选，回车=自动检测）:")
    print(f"  1. 自动检测（默认）")
    print(f"  2. 日语 (ja)")
    print(f"  3. 英语 (en)")
    print(f"  4. 中文 (zh)")
    lang_choice = input("请选择 (1/2/3/4，回车=1): ").strip()
    lang_map = {"2": "ja", "3": "en", "4": "zh"}
    language = lang_map.get(lang_choice, None)

    # 模型选择
    model_input = input("\nWhisper 模型 (tiny/small/medium/large-v3，回车=large-v3): ").strip()
    model = model_input if model_input else "large-v3"

    # 预加载模型
    if cached_model != model:
        load_model(model)
        cached_model = model

    # 处理
    try:
        output_path = process_local_video(
            video_path,
            model_name=model,
            language=language,
        )
        if output_path:
            print(f"\n{'='*50}")
            print(f"文案已保存到: {output_path}")
            with open(output_path, "r", encoding="utf-8") as f:
                content = f.read()
                if content.strip():
                    print(f"\n--- 文案预览 ---")
                    print(content[:500])
                    if len(content) > 500:
                        print("...(更多内容请查看文件)")
            print(f"{'='*50}")
    except Exception as e:
        print(f"[错误] {e}")


def _normalize_bv(bv_input: str) -> str:
    import re
    bv_input = bv_input.strip()
    pattern = r"(BV[A-Za-z0-9]+)"
    match = re.search(pattern, bv_input)
    if match:
        return match.group(1)
    if not bv_input.upper().startswith("BV"):
        return "BV" + bv_input
    return bv_input


def parse_pages(pages_str: str) -> list:
    """解析分P参数，如 '1,3,5' 或 '1-3'"""
    pages = []
    for part in pages_str.split(","):
        part = part.strip()
        if "-" in part:
            start, end = part.split("-", 1)
            pages.extend(range(int(start), int(end) + 1))
        else:
            pages.append(int(part))
    return pages


def _unique_paths(paths: list) -> list:
    """路径去重并保持原顺序，避免多P下载返回同一目录时重复处理。"""
    unique = []
    seen = set()
    for path in paths:
        key = os.path.abspath(path)
        if key in seen:
            continue
        seen.add(key)
        unique.append(path)
    return unique


def main():
    parser = argparse.ArgumentParser(
        description="bili2text-new - B站、公众号、抖音统一文案提取工具",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python main.py BV1xx411c7mD              # 完整流程
  python main.py BV1xx411c7mD --page 1     # 只下载第1P
  python main.py BV1xx411c7mD --page 1-3   # 下载第1到3P
  python main.py BV1xx411c7mD --model medium  # 使用medium模型
  python main.py --info BV1xx411c7mD       # 查看视频信息
  python main.py --subtitle BV1xx411c7mD   # 直接获取字幕（不下载视频）
  python main.py --download BV1xx411c7mD   # 仅下载视频
  python main.py --transcribe ./downloads/video/BVxxx  # 仅转录
  python main.py --local "C:/videos/my_video.mp4"       # 处理本地视频
  python main.py --local video.mp4 --lang ja            # 日语视频翻译
  python main.py "https://mp.weixin.qq.com/s/..."       # 提取公众号正文和图片
  python main.py "https://www.woshipm.com/evaluating/6437903.html"  # 提取人人都是产品经理正文和图片
  python main.py "https://v.douyin.com/..."             # 下载抖音视频并提取语音文案
        """,
    )

    parser.add_argument("bv", nargs="?", help="BV号、B站/公众号/人人都是产品经理/抖音链接、抖音分享口令")
    parser.add_argument("--info", action="store_true", help="仅查看视频信息")
    parser.add_argument("--download", action="store_true", help="仅下载视频（不转录）")
    parser.add_argument("--transcribe", metavar="VIDEO_DIR", help="仅转录指定目录的视频")
    parser.add_argument("--subtitle", action="store_true", help="直接获取视频字幕（不下载视频）")
    parser.add_argument("--local", "-l", metavar="VIDEO_PATH", help="处理本地视频文件（提取文案并翻译）")
    parser.add_argument("--lang", type=str, help="语言提示: zh(中文) / ja(日语) / en(英语)，默认自动检测")
    parser.add_argument("--page", type=str, help="指定下载的分P，如 '1' 或 '1,3' 或 '1-3'")
    parser.add_argument("--model", type=str, help="Whisper 模型大小 (tiny/small/medium/large)")
    parser.add_argument("--prompt", type=str, help="Whisper 转录提示词")
    parser.add_argument("--check", action="store_true", help="检查环境依赖")
    parser.add_argument(
        "--douyin-mode",
        choices=("auto", "caption", "transcribe"),
        default="auto",
        help="抖音处理方式：auto/transcribe=下载视频并语音转写；caption=仅保存发布标题（不是语音文案）",
    )
    parser.add_argument(
        "--analyze-images",
        choices=("auto", "always", "never"),
        default="auto",
        help="文章图片分析：有 MiniMax Key 时自动分析，或强制/关闭",
    )
    parser.add_argument("--max-images", type=int, default=None, help="最多分析的图片数，0 表示全部；公众号默认 20，人人都是产品经理默认 0")
    parser.add_argument(
        "--image-filter",
        choices=("relevance", "none"),
        default=None,
        help="文章图片分析范围：智能筛选或不筛选；公众号默认 relevance，人人都是产品经理默认 none",
    )
    parser.add_argument("--download-images", action="store_true", help="文章图片下载到本次文章目录")
    parser.add_argument("--save-raw-html", action="store_true", help="保存文章原始 HTML")
    parser.add_argument("--image-input", choices=("url", "data-url"), default="url", help="文章图片传给模型的方式")

    args = parser.parse_args()

    # 环境检查
    if args.check:
        print("[环境检查]")
        print(f"  Python: {sys.version}")
        ffmpeg_ok = check_ffmpeg()
        print(f"  ffmpeg: {'OK' if ffmpeg_ok else 'NOT FOUND'}")
        try:
            import faster_whisper
            print(f"  faster-whisper: OK ({faster_whisper.__version__})")
        except ImportError:
            print("  faster-whisper: NOT FOUND")
        try:
            import yt_dlp
            print(f"  yt-dlp: OK ({yt_dlp.version.__version__})")
        except ImportError:
            print("  yt-dlp: NOT FOUND")
        try:
            import requests
            import bs4
            print(f"  公众号/人人都是产品经理/抖音网页解析: OK (requests {requests.__version__}, beautifulsoup4 {bs4.__version__})")
        except ImportError:
            print("  公众号/人人都是产品经理/抖音网页解析: NOT FOUND")
        return

    # 公众号和抖音链接先路由到各自流程，B站逻辑保持不变。
    if args.bv:
        try:
            if _dispatch_web_source(args):
                return
        except Exception as exc:
            print(f"[错误] {exc}")
            sys.exit(1)

    # 查看信息
    if args.info:
        if not args.bv:
            print("[错误] 请提供BV号")
            sys.exit(1)
        cmd_info(args)
        return

    # 仅下载
    if args.download:
        if not args.bv:
            print("[错误] 请提供BV号")
            sys.exit(1)
        if args.page:
            args.page = parse_pages(args.page)
        cmd_download(args)
        return

    # 仅转录
    if args.transcribe:
        cmd_transcribe(args)
        return

    # 直接获取字幕
    if args.subtitle:
        if not args.bv:
            print("[错误] 请提供BV号")
            sys.exit(1)
        cmd_subtitle(args)
        return

    # 处理本地视频
    if args.local:
        cmd_local(args)
        return

    # 完整流程
    if not args.bv:
        # 交互模式
        interactive_mode()
        return

    if args.page:
        args.page = parse_pages(args.page)
    cmd_full(args)


def _fast_exit_after_successful_transcription() -> None:
    """绕过 Windows CUDA 运行库在解释器退出阶段的已知析构崩溃。"""
    if os.name != "nt":
        return
    transcriber = sys.modules.get("transcriber")
    if transcriber is None or getattr(transcriber, "_model", None) is None:
        return
    # 业务文件都已在各流程内关闭；先刷新控制台，再跳过有缺陷的 C 扩展析构。
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)


def interactive_mode():
    """交互式模式：自动识别 B站、公众号、人人都是产品经理、抖音与本地视频。"""
    print("=" * 50)
    print("  bili2text-new - 多来源文案提取")
    print("  支持: B站 / 微信公众号 / 人人都是产品经理 / 抖音 / 本地视频")
    print("  输入 q 退出")
    print("=" * 50)

    # 预加载依赖
    from downloader import get_video_info, download_video, download_all_pages
    from subtitle_fetcher import fetch_subtitles, save_subtitles
    from audio_processor import process_audio
    from transcriber import load_model, transcribe_and_save
    from local_video import process_local_video

    config = get_config()
    cached_model = None  # 缓存已加载的模型名，避免重复加载

    while True:
        user_input = input("\n请输入链接、BV号或本地视频路径（输入 q 退出）: ").strip()
        if not user_input:
            print("[错误] 输入不能为空")
            continue
        if user_input.lower() == "q":
            print("再见！")
            break

        # 检测是否为本地文件路径（先去引号）
        cleaned = user_input.strip('"').strip("'")
        if os.path.isfile(cleaned):
            if not check_ffmpeg():
                print("\n本地视频转写需要先安装 ffmpeg。")
                continue
            _interactive_local(cleaned, cached_model)
            continue

        # 检测是否看起来像本地路径但文件不存在（有盘符或以 \ 开头）
        has_drive = len(cleaned) >= 2 and cleaned[0].isalpha() and cleaned[1] == ":"
        if has_drive or cleaned.startswith("\\"):
            print(f"[错误] 文件不存在: {cleaned}")
            continue

        source = detect_source(user_input)
        if source in {"wechat", "woshipm", "douyin"}:
            source_args = SimpleNamespace(
                bv=user_input,
                analyze_images="auto",
                max_images=20 if source == "wechat" else 0,
                image_filter="relevance" if source == "wechat" else "none",
                image_input="url",
                download_images=False,
                save_raw_html=False,
                douyin_mode="auto",
                model=None,
                prompt=None,
            )
            try:
                _dispatch_web_source(source_args)
            except Exception as exc:
                print(f"[错误] {exc}")
            continue
        if source == "unknown" and extract_first_url(user_input):
            print("[错误] 暂不支持这个链接。目前支持 B站、微信公众号、人人都是产品经理和抖音链接。")
            continue

        # 以下为 BV 号 / B站链接流程
        bv = user_input

        # 查看信息
        try:
            info = get_video_info(bv)
        except Exception as e:
            print(f"[错误] 获取视频信息失败: {e}")
            continue

        print(f"\n视频信息:")
        print(f"  标题: {info['title']}")
        print(f"  UP主: {info['uploader']}")
        print(f"  时长: {info['duration']:.0f} 秒")
        print(f"  分P数: {info['pages']}")

        # 先检查是否有字幕可以获取
        print(f"\n[检查] 正在检查视频字幕...")
        try:
            sub_data = fetch_subtitles(bv)
        except Exception as e:
            print(f"  [字幕] 检查失败: {e}")
            sub_data = {"has_subtitle": False, "subtitles": {}, "pages": []}

        if sub_data["has_subtitle"]:
            print(f"  [字幕] 发现字幕！可以直接获取视频文案（无需下载视频）")

            choice = input(f"\n选择获取方式:\n  1. 直接获取字幕文案（快速，不需要下载视频）\n  2. 下载视频 + 语音识别（更准确，耗时较长）\n请选择 (1/2，回车=1): ").strip()
            if choice != "2":
                # 直接保存字幕
                bv_clean = _normalize_bv(bv)
                output_path = save_subtitles(sub_data, bv_clean)

                print(f"\n{'='*50}")
                print(f"文案已保存到: {output_path}")

                # 预览
                with open(output_path, "r", encoding="utf-8") as f:
                    content = f.read()
                    preview = content[:500]
                    print(f"\n--- 文案预览 ---")
                    print(preview)
                    if len(content) > 500:
                        print("...(更多内容请查看文件)")
                print(f"{'='*50}")
                continue

        # 没有字幕或用户选择下载视频
        if not sub_data["has_subtitle"]:
            print(f"  [字幕] 该视频没有字幕，需要下载视频进行语音识别")

        if not check_ffmpeg():
            print("\n下载合并和语音转写需要先安装 ffmpeg。")
            continue

        # 选择分P
        pages = None
        if info['pages'] > 1:
            page_input = input(f"\n下载哪些分P？(回车=全部, 或输入如 1,3 或 1-3): ").strip()
            if page_input:
                pages = parse_pages(page_input)

        # 选择模型
        model_input = input("\nWhisper 模型 (tiny/small/medium/large-v3，回车=large-v3): ").strip()
        model = model_input if model_input else "large-v3"

        # 开始处理
        print(f"\n{'='*50}")
        print("开始处理...")
        print(f"{'='*50}")

        # 下载
        print("\n[步骤 1/3] 下载视频...")
        try:
            if pages:
                video_dirs = []
                for p in pages:
                    path = download_video(bv, page=p)
                    video_dirs.append(path)
            else:
                video_dirs = download_all_pages(bv)
        except Exception as e:
            error_msg = str(e)
            print(f"\n[错误] 下载失败: {error_msg}")

            # 下载失败，如果有字幕就兜底
            if sub_data["has_subtitle"]:
                print(f"\n[提示] 视频下载需要登录，但该视频有字幕，可以直接获取文案！")
                use_sub = input("是否直接获取字幕文案？(y/n，回车=y): ").strip().lower()
                if use_sub != "n":
                    bv_clean = _normalize_bv(bv)
                    output_path = save_subtitles(sub_data, bv_clean)
                    print(f"\n{'='*50}")
                    print(f"文案已保存到: {output_path}")
                    with open(output_path, "r", encoding="utf-8") as f:
                        content = f.read()
                        if content.strip():
                            print(f"\n--- 文案预览 ---")
                            print(content[:500])
                            if len(content) > 500:
                                print("...(更多内容请查看文件)")
                    print(f"{'='*50}")
                    continue

            # 没有字幕，提示用户获取 Cookie
            print(f"\n{'='*50}")
            print("[提示] 该视频需要登录才能下载，解决方法：")
            print("  1. 导出浏览器Cookie到 cookies.txt（推荐）")
            print("     - 安装Chrome插件 'Get cookies.txt LOCALLY'")
            print("     - 打开 bilibili.com 登录后导出cookies")
            print("     - 保存为 cookies.txt 到项目目录")
            print("  2. 在 config.env 中填写 BILIBILI_COOKIE")
            print(f"{'='*50}")
            continue

        # 加载模型（相同模型只加载一次）
        print("\n[步骤 2/3] 加载模型...")
        if cached_model != model:
            load_model(model)
            cached_model = model
        else:
            print(f"  模型 {model} 已加载，跳过重复加载")

        # 转录
        print("\n[步骤 3/3] 提取音频并转录...")
        bv_clean = _normalize_bv(bv)
        prompt = f"以下是普通话的句子。这是一个关于{info['title']}的视频。"
        results = []

        video_dirs = _unique_paths(video_dirs)

        for idx, video_dir in enumerate(video_dirs):
            output_name = bv_clean if len(video_dirs) == 1 else f"{bv_clean}_part{idx+1}"
            print(f"\n--- 处理 {idx+1}/{len(video_dirs)}: {output_name} ---")

            slice_dir = process_audio(video_dir, output_name)
            output_path = transcribe_and_save(slice_dir, output_name, language="zh", prompt=prompt)
            results.append(output_path)

        print(f"\n{'='*50}")
        print(f"全部完成！共生成 {len(results)} 个文案文件：")
        for path in results:
            print(f"  → {path}")

        # 显示文案内容预览
        if results:
            print(f"\n--- 文案预览 ---")
            with open(results[0], "r", encoding="utf-8") as f:
                content = f.read()
                preview = content[:500]
                print(preview)
                if len(content) > 500:
                    print("...(更多内容请查看文件)")
        print(f"{'='*50}")


if __name__ == "__main__":
    main()
    _fast_exit_after_successful_transcription()
