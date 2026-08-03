from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from wechat_article_extractor import (
    analyze_images,
    main,
    parse_article,
    parse_relevance_result,
    should_analyze_relevance,
)


class ParserTest(unittest.TestCase):
    def test_parse_sample_wechat_article(self):
        html = (ROOT / "tests" / "sample_wechat_article.html").read_text(encoding="utf-8")
        article = parse_article(html, "https://mp.weixin.qq.com/s/example", "https://mp.weixin.qq.com/s/example")

        self.assertEqual(article.metadata["title"], "测试公众号文章")
        self.assertEqual(article.metadata["account"], "测试号")
        self.assertIn("第一段正文。", article.text_blocks)
        self.assertIn("第二段正文，包含 重点 。", article.text_blocks)
        self.assertEqual(len(article.images), 2)
        self.assertEqual(article.images[0].alt, "测试图片")

    def test_js_metadata_keeps_direct_chinese_text(self):
        html = """
        <html><head><script>
          var nickname = "纯JS账号";
          var msg_title = "纯JS标题".html(false);
          var msg_desc = "纯JS摘要";
          var ct = "1718000000";
        </script></head><body><div id="js_content"><p>正文</p></div></body></html>
        """
        article = parse_article(html, "https://mp.weixin.qq.com/s/example", "https://mp.weixin.qq.com/s/example")

        self.assertEqual(article.metadata["title"], "纯JS标题")
        self.assertEqual(article.metadata["account"], "纯JS账号")
        self.assertEqual(article.metadata["summary"], "纯JS摘要")
        self.assertTrue(article.metadata["publish_time"])

    def test_relevance_filter_skips_meme(self):
        relevance = parse_relevance_result(
            '{"is_relevant_knowledge": false, "confidence": 0.91, "category": "meme", '
            '"reason": "只是玩笑反应图", "suggested_action": "skip"}'
        )

        self.assertFalse(should_analyze_relevance(relevance, 0.55))
        self.assertEqual(relevance["category"], "meme")

    def test_relevance_filter_fails_open_on_bad_json(self):
        relevance = parse_relevance_result("这张图可能是工具界面，建议分析")

        self.assertTrue(should_analyze_relevance(relevance, 0.55))
        self.assertEqual(relevance["suggested_action"], "analyze")

    def test_zero_max_images_selects_every_image(self):
        import tempfile

        html = (ROOT / "tests" / "sample_wechat_article.html").read_text(encoding="utf-8")
        article = parse_article(html, "https://mp.weixin.qq.com/s/example", "https://mp.weixin.qq.com/s/example")
        with tempfile.TemporaryDirectory() as temp_dir:
            analyze_images(
                article,
                mode="always",
                api_key="",
                base_url="https://api.minimax.chat/v1",
                model="MiniMax-M3",
                max_images=0,
                image_filter="none",
                relevance_threshold=0.55,
                image_input="url",
                download_images=False,
                out_dir=Path(temp_dir),
                timeout=1,
                retries=0,
                max_image_bytes=1024,
            )

        self.assertEqual(len(article.images), 2)
        self.assertTrue(all(image.error for image in article.images))

    def test_offline_main_writes_under_requested_wechat_root(self):
        import tempfile

        with tempfile.TemporaryDirectory() as temp_dir:
            result = main([
                "--html-file", str(ROOT / "tests" / "sample_wechat_article.html"),
                "--out-dir", str(Path(temp_dir) / "outputs" / "公众号"),
                "--analyze-images", "never",
            ])
            self.assertEqual(result, 0)
            self.assertEqual(len(list((Path(temp_dir) / "outputs" / "公众号").glob("*/article.md"))), 1)


if __name__ == "__main__":
    unittest.main()
