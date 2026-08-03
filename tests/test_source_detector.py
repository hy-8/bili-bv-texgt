import unittest

from source_detector import detect_source, extract_first_url


class SourceDetectorTest(unittest.TestCase):
    def test_extracts_url_from_douyin_share_text(self):
        value = "3.21 复制打开抖音，看看视频 https://v.douyin.com/abc123/  好内容"
        self.assertEqual(extract_first_url(value), "https://v.douyin.com/abc123/")
        self.assertEqual(detect_source(value), "douyin")

    def test_detects_wechat_and_bilibili(self):
        self.assertEqual(detect_source("https://mp.weixin.qq.com/s/example"), "wechat")
        self.assertEqual(detect_source("https://www.woshipm.com/evaluating/6437903.html"), "woshipm")
        self.assertEqual(detect_source("BV1xx411c7mD"), "bilibili")


if __name__ == "__main__":
    unittest.main()
