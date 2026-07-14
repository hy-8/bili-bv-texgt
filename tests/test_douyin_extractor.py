import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote

from douyin_extractor import DouyinInfo, extract_douyin, extract_from_html, has_meaningful_caption, write_outputs


class DouyinExtractorTest(unittest.TestCase):
    def test_extracts_render_data_without_video_download(self):
        payload = {
            "loaderData": {
                "video": {
                    "aweme_detail": {
                        "aweme_id": "741234567890",
                        "desc": "这是测试抖音文案 #AI",
                        "create_time": 1718000000,
                        "author": {"nickname": "测试作者", "unique_id": "tester"},
                        "video": {
                            "duration": 12500,
                            "play_addr": {"url_list": ["https://example.com/video.mp4"]},
                        },
                    }
                }
            }
        }
        html = (
            '<html><head><meta property="og:title" content="测试视频"></head>'
            f'<body><script id="RENDER_DATA">{quote(json.dumps(payload, ensure_ascii=False))}</script></body></html>'
        )
        info = extract_from_html(html, "https://v.douyin.com/example/", "https://www.douyin.com/video/741234567890")
        self.assertEqual(info.caption, "这是测试抖音文案 #AI")
        self.assertEqual(info.uploader, "测试作者")
        self.assertEqual(info.duration, 12.5)
        self.assertEqual(info.video_urls, ["https://example.com/video.mp4"])
        self.assertTrue(has_meaningful_caption(info.caption))

    def test_writes_text_and_json_in_target_folder(self):
        info = DouyinInfo(
            source_url="https://v.douyin.com/example/",
            final_url="https://www.douyin.com/video/741234567890",
            video_id="741234567890",
            caption="一条可以直接读取的发布文案",
            uploader="作者",
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            text_path, json_path = write_outputs(info, Path(temp_dir))
            self.assertIn("一条可以直接读取的发布文案", text_path.read_text(encoding="utf-8"))
            self.assertEqual(json.loads(json_path.read_text(encoding="utf-8"))["video_id"], "741234567890")

    @patch("douyin_extractor.transcribe_douyin_video", return_value="视频中真正说出的内容")
    @patch("douyin_extractor.download_douyin_video", return_value="downloads/video/抖音/1")
    @patch("douyin_extractor.extract_douyin_info")
    def test_auto_mode_downloads_and_transcribes_even_when_caption_exists(
        self, mock_info, mock_download, mock_transcribe
    ):
        mock_info.return_value = (
            DouyinInfo(
                source_url="https://v.douyin.com/example/",
                final_url="https://www.douyin.com/video/1",
                video_id="1",
                caption="已有发布文案",
            ),
            [],
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            result = extract_douyin(
                "https://v.douyin.com/example/",
                out_dir=Path(temp_dir) / "outputs" / "抖音",
                video_root=Path(temp_dir) / "downloads" / "video",
                mode="auto",
            )
            content = result.text_path.read_text(encoding="utf-8")
        mock_download.assert_called_once()
        mock_transcribe.assert_called_once()
        self.assertIn("视频中真正说出的内容", content)
        self.assertTrue(content.startswith("抖音视频语音文案"))

    @patch("douyin_extractor.transcribe_douyin_video", return_value="视频语音转写结果")
    @patch("douyin_extractor.download_douyin_video", return_value="downloads/video/抖音/1")
    @patch("douyin_extractor.extract_douyin_info")
    def test_transcribe_mode_reuses_video_pipeline(self, mock_info, mock_download, mock_transcribe):
        mock_info.return_value = (
            DouyinInfo(
                source_url="https://v.douyin.com/example/",
                final_url="https://www.douyin.com/video/1",
                video_id="1",
                caption="已有发布文案",
            ),
            [],
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            result = extract_douyin(
                "https://v.douyin.com/example/",
                out_dir=Path(temp_dir) / "outputs" / "抖音",
                video_root=Path(temp_dir) / "downloads" / "video",
                mode="transcribe",
            )
            self.assertIn("视频语音转写结果", result.text_path.read_text(encoding="utf-8"))
        mock_download.assert_called_once()
        mock_transcribe.assert_called_once()

    @patch("douyin_extractor.download_douyin_video")
    @patch("douyin_extractor.extract_douyin_info")
    def test_caption_mode_is_the_only_mode_that_skips_video(self, mock_info, mock_download):
        mock_info.return_value = (
            DouyinInfo(
                source_url="https://v.douyin.com/example/",
                final_url="https://www.douyin.com/video/1",
                video_id="1",
                caption="仅发布标题",
            ),
            [],
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            result = extract_douyin(
                "https://v.douyin.com/example/",
                out_dir=Path(temp_dir) / "outputs" / "抖音",
                video_root=Path(temp_dir) / "downloads" / "video",
                mode="caption",
            )
            content = result.text_path.read_text(encoding="utf-8")
        mock_download.assert_not_called()
        self.assertIn("不是视频语音文案", content)

    @patch("douyin_extractor.download_douyin_video", side_effect=RuntimeError("下载受限"))
    @patch("douyin_extractor.extract_douyin_info")
    def test_failed_auto_mode_does_not_leave_title_as_transcript(self, mock_info, mock_download):
        mock_info.return_value = (
            DouyinInfo(
                source_url="https://v.douyin.com/example/",
                final_url="https://www.douyin.com/video/1",
                video_id="1",
                caption="这只是发布标题",
            ),
            [],
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir) / "outputs" / "抖音"
            with self.assertRaisesRegex(RuntimeError, "视频下载或语音转写未成功"):
                extract_douyin(
                    "https://v.douyin.com/example/",
                    out_dir=output_dir,
                    video_root=Path(temp_dir) / "downloads" / "video",
                    mode="auto",
                )
            self.assertEqual(list(output_dir.glob("*.txt")), [])
            self.assertEqual(len(list(output_dir.glob("*.json"))), 1)
        mock_download.assert_called_once()


if __name__ == "__main__":
    unittest.main()
