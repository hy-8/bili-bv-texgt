from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from source_detector import detect_source
from woshipm_extractor import main, parse_article


class WoshipmExtractorTest(unittest.TestCase):
    def test_parse_sample_woshipm_article(self):
        html = (ROOT / "tests" / "sample_woshipm_article.html").read_text(encoding="utf-8")
        article = parse_article(
            html,
            "https://www.woshipm.com/evaluating/6437903.html",
            "https://www.woshipm.com/evaluating/6437903.html",
        )

        self.assertEqual(article.metadata["title"], "测试产品经理文章")
        self.assertEqual(article.metadata["author"], "测试作者")
        self.assertEqual(article.metadata["platform"], "人人都是产品经理")
        self.assertEqual(article.metadata["category"], "evaluating")
        self.assertIn("这是文章第一段正文。", article.text_blocks)
        self.assertIn("第二段正文，包含 重点 。", article.text_blocks)
        self.assertEqual(len(article.images), 2)
        self.assertEqual(article.images[0].alt, "流程图")

    def test_offline_main_writes_under_requested_woshipm_root(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            result = main([
                "--html-file", str(ROOT / "tests" / "sample_woshipm_article.html"),
                "--out-dir", str(Path(temp_dir) / "outputs" / "人人都是产品经理"),
                "--analyze-images", "never",
            ])
            self.assertEqual(result, 0)
            self.assertEqual(
                len(list((Path(temp_dir) / "outputs" / "人人都是产品经理").glob("*/article.md"))),
                1,
            )

    def test_source_detector_recognizes_woshipm(self):
        self.assertEqual(detect_source("https://www.woshipm.com/evaluating/6437903.html"), "woshipm")


if __name__ == "__main__":
    unittest.main()
