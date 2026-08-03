import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from web_app import QueueTask, SequentialQueue, create_app


class SequentialQueueTest(unittest.TestCase):
    def setUp(self):
        self.queue = SequentialQueue(start_worker=False)

    def test_adds_supported_sources_in_input_order(self):
        bili = self.queue.add("BV1xx411c7mD")
        wechat = self.queue.add("https://mp.weixin.qq.com/s/example")
        woshipm = self.queue.add("https://www.woshipm.com/evaluating/6437903.html")
        douyin = self.queue.add("复制打开抖音 https://v.douyin.com/example/")

        self.assertEqual(
            [task.source for task in self.queue.tasks],
            ["bilibili", "wechat", "woshipm", "douyin"],
        )
        self.assertEqual(bili.status, "waiting")
        self.assertEqual(wechat.source_name, "公众号")
        self.assertEqual(woshipm.source_name, "人人都是产品经理")
        self.assertEqual(douyin.source_name, "抖音")

    def test_rejects_unknown_input(self):
        with self.assertRaisesRegex(ValueError, "暂不支持"):
            self.queue.add("https://example.com/not-supported")

    def test_moves_and_reorders_waiting_tasks(self):
        first = self.queue.add("BV1xx411c7mD")
        second = self.queue.add("BV1xx411c7mE")
        third = self.queue.add("BV1xx411c7mF")

        self.queue.move(third.id, "up")
        self.assertEqual([task.id for task in self.queue.tasks], [first.id, third.id, second.id])

        self.queue.reorder(second.id, first.id)
        self.assertEqual([task.id for task in self.queue.tasks], [second.id, first.id, third.id])

    def test_running_task_cannot_be_moved_or_removed(self):
        task = self.queue.add("BV1xx411c7mD")
        task.status = "running"

        with self.assertRaisesRegex(ValueError, "只能调整"):
            self.queue.move(task.id, "down")
        with self.assertRaisesRegex(ValueError, "不能移除"):
            self.queue.remove(task.id)

    def test_progress_parser_maps_download_and_transcription(self):
        task = QueueTask(id="task", value="BV1xx411c7mD", source="bilibili", source_name="B站")

        self.queue._update_progress(task, "下载进度: 50.0% | 速度: 2MiB/s")
        self.assertEqual(task.stage, "下载视频")
        self.assertGreaterEqual(task.progress, 34)

        self.queue._update_progress(task, "[转录] 3/4: 3.mp3")
        self.assertEqual(task.stage, "Whisper 转写 3/4")
        self.assertGreaterEqual(task.progress, 88)

        self.queue._update_progress(task, "[图片] 已处理 7/10")
        self.assertEqual(task.stage, "分析图片 7/10")
        self.assertGreaterEqual(task.progress, 69)

    def test_wechat_image_scope_builds_non_interactive_command(self):
        all_images = self.queue.add(
            "https://mp.weixin.qq.com/s/all",
            image_scope="all",
            max_images=20,
        )
        partial = self.queue.add(
            "https://mp.weixin.qq.com/s/partial",
            image_scope="partial",
            max_images=8,
        )

        all_command = self.queue._task_command(all_images)
        partial_command = self.queue._task_command(partial)
        self.assertEqual(all_images.max_images, 0)
        self.assertIn("none", all_command)
        self.assertIn("0", all_command)
        self.assertEqual(partial.max_images, 8)
        self.assertIn("relevance", partial_command)
        self.assertIn("8", partial_command)

    def test_woshipm_defaults_to_all_images_in_command(self):
        task = self.queue.add("https://www.woshipm.com/evaluating/6437903.html")

        self.assertEqual(task.image_scope, "all")
        self.assertEqual(task.max_images, 0)
        self.assertIn("全部图片", task.public_dict()["image_setting"])

        command = self.queue._task_command(task)
        self.assertIn("none", command)
        self.assertIn("0", command)

    def test_task_subprocess_collects_new_text_result(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            output_dir = root / "outputs"
            output_dir.mkdir()
            output_path = output_dir / "BV1xx411c7mD.txt"
            script = root / "fake_main.py"
            script.write_text(
                "from pathlib import Path\n"
                "print('[步骤 1/4] 获取视频信息...', flush=True)\n"
                "print('[转录] 1/1: 1.mp3', flush=True)\n"
                f"Path({str(output_path)!r}).write_text('测试语音文案', encoding='utf-8')\n"
                "print('文案已保存到: result', flush=True)\n",
                encoding="utf-8",
            )
            task = QueueTask(
                id="task",
                value="BV1xx411c7mD",
                source="bilibili",
                source_name="B站",
                status="running",
            )

            with patch("web_app.MAIN_SCRIPT", script), patch.object(
                self.queue, "_source_output_root", return_value=output_dir
            ):
                self.queue._run_task(task)

            self.assertEqual(task.status, "completed")
            self.assertEqual(task.progress, 100)
            self.assertEqual(task.result_content, "测试语音文案")
            self.assertEqual(task.result_name, output_path.name)

    def test_completed_result_survives_known_cuda_shutdown_crash(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir) / "outputs"
            output_dir.mkdir()
            output_path = output_dir / "BV1xx411c7mD.txt"
            task = QueueTask(
                id="task",
                value="BV1xx411c7mD",
                source="bilibili",
                source_name="B站",
                status="running",
            )

            def start_process(*_args, **_kwargs):
                output_path.write_text("完整文案", encoding="utf-8")
                process = Mock()
                process.stdout = io.StringIO(
                    "[转录] 文案已保存到: outputs\\BV1xx411c7mD.txt\n"
                    "全部完成！共生成 1 个文案文件：\n"
                )
                process.wait.return_value = -1073740791
                return process

            with patch.object(self.queue, "_source_output_root", return_value=output_dir), patch(
                "web_app.subprocess.Popen", side_effect=start_process
            ):
                self.queue._run_task(task)

            self.assertEqual(task.status, "completed")
            self.assertEqual(task.progress, 100)
            self.assertEqual(task.result_content, "完整文案")
            self.assertTrue(any("退出清理异常" in line for line in task.logs))

    def test_other_nonzero_exit_stays_failed_even_when_a_result_exists(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir) / "outputs"
            output_dir.mkdir()
            output_path = output_dir / "BV1xx411c7mD.txt"
            task = QueueTask(
                id="task",
                value="BV1xx411c7mD",
                source="bilibili",
                source_name="B站",
                status="running",
            )

            def start_process(*_args, **_kwargs):
                output_path.write_text("不确定是否完整", encoding="utf-8")
                process = Mock()
                process.stdout = io.StringIO("全部完成！共生成 1 个文案文件：\n")
                process.wait.return_value = 2
                return process

            with patch.object(self.queue, "_source_output_root", return_value=output_dir), patch(
                "web_app.subprocess.Popen", side_effect=start_process
            ):
                self.queue._run_task(task)

            self.assertEqual(task.status, "failed")
            self.assertIn("退出码 2", task.error)


class WebApiTest(unittest.TestCase):
    def setUp(self):
        self.queue = SequentialQueue(start_worker=False)
        self.app = create_app(self.queue)
        self.app.config.update(TESTING=True)
        self.client = self.app.test_client()

    def test_index_and_initial_state(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("文案提取工作台", response.get_data(as_text=True))
        response.close()

        asset = self.client.get("/assets/app.js")
        self.assertEqual(asset.status_code, 200)
        asset.close()

        state = self.client.get("/api/state").get_json()
        self.assertFalse(state["enabled"])
        self.assertEqual(state["tasks"], [])

    def test_add_start_pause_and_clear_tasks(self):
        response = self.client.post("/api/tasks", json={"value": "BV1xx411c7mD"})
        self.assertEqual(response.status_code, 201)
        task_id = response.get_json()["task"]["id"]

        state = self.client.post("/api/queue/start").get_json()
        self.assertTrue(state["enabled"])
        state = self.client.post("/api/queue/pause").get_json()
        self.assertFalse(state["enabled"])

        response = self.client.delete(f"/api/tasks/{task_id}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["tasks"], [])

    def test_invalid_source_returns_readable_error(self):
        response = self.client.post("/api/tasks", json={"value": "https://example.com"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("暂不支持", response.get_json()["error"])

    def test_wechat_image_options_are_saved_and_validated(self):
        response = self.client.post(
            "/api/tasks",
            json={
                "value": "https://mp.weixin.qq.com/s/example",
                "image_scope": "partial",
                "max_images": 12,
            },
        )
        self.assertEqual(response.status_code, 201)
        task = response.get_json()["task"]
        self.assertEqual(task["image_scope"], "partial")
        self.assertEqual(task["max_images"], 12)
        self.assertIn("最多 12 张", task["image_setting"])

        response = self.client.post(
            "/api/tasks",
            json={
                "value": "https://mp.weixin.qq.com/s/example",
                "image_scope": "partial",
                "max_images": 0,
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("1 到 200", response.get_json()["error"])

    def test_woshipm_api_defaults_to_all_images(self):
        response = self.client.post(
            "/api/tasks",
            json={"value": "https://www.woshipm.com/evaluating/6437903.html"},
        )
        self.assertEqual(response.status_code, 201)
        task = response.get_json()["task"]
        self.assertEqual(task["image_scope"], "all")
        self.assertEqual(task["max_images"], 0)
        self.assertEqual(task["image_setting"], "全部图片")

    def test_reorder_api_updates_queue(self):
        first = self.client.post("/api/tasks", json={"value": "BV1xx411c7mD"}).get_json()["task"]
        second = self.client.post("/api/tasks", json={"value": "BV1xx411c7mE"}).get_json()["task"]

        response = self.client.post(
            "/api/tasks/reorder",
            json={"task_id": second["id"], "target_id": first["id"]},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual([item["id"] for item in response.get_json()["tasks"]], [second["id"], first["id"]])


if __name__ == "__main__":
    unittest.main()
