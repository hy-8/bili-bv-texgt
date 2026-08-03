import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from main import _dispatch_web_source, _fast_exit_after_successful_transcription, cmd_local


class MainRoutingTest(unittest.TestCase):
    @patch("main.cmd_woshipm")
    def test_dispatches_woshipm_url(self, mock_woshipm):
        args = SimpleNamespace(bv="https://www.woshipm.com/evaluating/6437903.html")
        self.assertTrue(_dispatch_web_source(args))
        mock_woshipm.assert_called_once_with(args)

    @patch("main.cmd_douyin")
    def test_dispatches_douyin_share_text(self, mock_douyin):
        args = SimpleNamespace(bv="复制打开抖音 https://v.douyin.com/example/")
        self.assertTrue(_dispatch_web_source(args))
        mock_douyin.assert_called_once_with(args)

    def test_local_video_command_still_runs_original_pipeline(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            video = Path(temp_dir) / "sample.mp4"
            output = Path(temp_dir) / "sample.txt"
            video.write_bytes(b"test")
            output.write_text("本地视频转写结果", encoding="utf-8")
            args = SimpleNamespace(local=str(video), model="tiny", lang="zh")
            with patch("local_video.process_local_video", return_value=str(output)) as process:
                cmd_local(args)
            process.assert_called_once_with(str(video), model_name="tiny", language="zh")

    def test_successful_windows_transcription_flushes_then_fast_exits(self):
        fake_transcriber = SimpleNamespace(_model=object())
        with patch.dict(sys.modules, {"transcriber": fake_transcriber}), patch(
            "main.os.name", "nt"
        ), patch("main.sys.stdout.flush") as flush_stdout, patch(
            "main.sys.stderr.flush"
        ) as flush_stderr, patch("main.os._exit") as fast_exit:
            _fast_exit_after_successful_transcription()

        flush_stdout.assert_called_once_with()
        flush_stderr.assert_called_once_with()
        fast_exit.assert_called_once_with(0)

    def test_fast_exit_is_skipped_without_a_loaded_model(self):
        fake_transcriber = SimpleNamespace(_model=None)
        with patch.dict(sys.modules, {"transcriber": fake_transcriber}), patch(
            "main.os.name", "nt"
        ), patch("main.os._exit") as fast_exit:
            _fast_exit_after_successful_transcription()

        fast_exit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
