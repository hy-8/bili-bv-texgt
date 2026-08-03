"""bili2text-new 本地网页工作台：顺序队列、进度与结果预览。"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, request, send_from_directory

from config import get_config
from source_detector import detect_source


ROOT = Path(__file__).resolve().parent
WEB_DIR = ROOT / "web"
MAIN_SCRIPT = ROOT / "main.py"
SOURCE_NAMES = {
    "bilibili": "B站",
    "wechat": "公众号",
    "woshipm": "人人都是产品经理",
    "douyin": "抖音",
}

# faster-whisper/ctranslate2 在 Windows CUDA 资源卸载阶段偶发的 fail-fast。
# 主流程可能已经完整保存结果，所以只在结果和完成日志都可验证时容错。
WINDOWS_CUDA_SHUTDOWN_EXIT_CODE = 0xC0000409


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


@dataclass
class QueueTask:
    id: str
    value: str
    source: str
    source_name: str
    status: str = "waiting"
    stage: str = "等待处理"
    progress: int = 0
    created_at: str = field(default_factory=_now)
    started_at: str = ""
    completed_at: str = ""
    elapsed_seconds: float = 0.0
    logs: list[str] = field(default_factory=list)
    result_paths: list[str] = field(default_factory=list)
    result_name: str = ""
    result_content: str = ""
    result_dir: str = ""
    error: str = ""
    image_scope: str = ""
    max_images: int = 0

    def public_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["display_value"] = self.value if len(self.value) <= 76 else self.value[:73] + "..."
        if self.source in {"wechat", "woshipm"}:
            payload["image_setting"] = (
                "全部图片"
                if self.image_scope == "all"
                else f"智能筛选，最多 {self.max_images} 张"
            )
        else:
            payload["image_setting"] = ""
        return payload


class SequentialQueue:
    """单 worker 队列，保证任何时刻最多运行一个提取任务。"""

    def __init__(self, *, start_worker: bool = True) -> None:
        self.tasks: list[QueueTask] = []
        self.enabled = False
        self._condition = threading.Condition(threading.RLock())
        self._closed = False
        self._worker: threading.Thread | None = None
        if start_worker:
            self._worker = threading.Thread(target=self._worker_loop, name="extract-queue", daemon=True)
            self._worker.start()

    def add(self, value: str, *, image_scope: str = "", max_images: int = 20) -> QueueTask:
        value = (value or "").strip()
        if not value:
            raise ValueError("请输入链接或 BV 号")
        source = detect_source(value)
        if source not in SOURCE_NAMES:
            raise ValueError("暂不支持该内容，请输入 B站 BV号、公众号、人人都是产品经理或抖音链接")
        if source in {"wechat", "woshipm"}:
            if not image_scope:
                image_scope = "partial" if source == "wechat" else "all"
            image_scope = image_scope.strip().lower()
            if image_scope not in {"all", "partial"}:
                raise ValueError("文章图片范围必须选择全部图片或部分图片")
            try:
                max_images = int(max_images)
            except (TypeError, ValueError) as exc:
                raise ValueError("部分图片的数量必须是整数") from exc
            if image_scope == "partial" and not 1 <= max_images <= 200:
                raise ValueError("部分图片的数量必须在 1 到 200 之间")
            if image_scope == "all":
                max_images = 0
        else:
            image_scope = ""
            max_images = 0
        task = QueueTask(
            id=uuid.uuid4().hex[:10],
            value=value,
            source=source,
            source_name=SOURCE_NAMES[source],
            image_scope=image_scope,
            max_images=max_images,
        )
        with self._condition:
            self.tasks.append(task)
            self._condition.notify_all()
        return task

    def start(self) -> None:
        with self._condition:
            self.enabled = True
            self._condition.notify_all()

    def pause(self) -> None:
        with self._condition:
            self.enabled = False

    def move(self, task_id: str, direction: str) -> None:
        if direction not in {"up", "down"}:
            raise ValueError("无效的移动方向")
        with self._condition:
            index = self._index(task_id)
            task = self.tasks[index]
            if task.status != "waiting":
                raise ValueError("只能调整等待中任务的顺序")
            step = -1 if direction == "up" else 1
            target = index + step
            while 0 <= target < len(self.tasks) and self.tasks[target].status != "waiting":
                target += step
            if 0 <= target < len(self.tasks):
                self.tasks[index], self.tasks[target] = self.tasks[target], self.tasks[index]

    def reorder(self, task_id: str, target_id: str) -> None:
        with self._condition:
            if task_id == target_id:
                return
            source_index = self._index(task_id)
            target_index = self._index(target_id)
            source_task = self.tasks[source_index]
            target_task = self.tasks[target_index]
            if source_task.status != "waiting" or target_task.status != "waiting":
                raise ValueError("只能拖动等待中的任务")
            task = self.tasks.pop(source_index)
            target_index = self._index(target_id)
            self.tasks.insert(target_index, task)

    def remove(self, task_id: str) -> None:
        with self._condition:
            index = self._index(task_id)
            if self.tasks[index].status == "running":
                raise ValueError("正在处理的任务不能移除")
            self.tasks.pop(index)

    def clear_finished(self) -> None:
        with self._condition:
            self.tasks = [task for task in self.tasks if task.status not in {"completed", "failed"}]

    def state(self) -> dict[str, Any]:
        with self._condition:
            tasks = [task.public_dict() for task in self.tasks]
            counts = {
                "waiting": sum(task.status == "waiting" for task in self.tasks),
                "running": sum(task.status == "running" for task in self.tasks),
                "completed": sum(task.status == "completed" for task in self.tasks),
                "failed": sum(task.status == "failed" for task in self.tasks),
            }
            running = next((task.id for task in self.tasks if task.status == "running"), "")
            return {"enabled": self.enabled, "running_id": running, "counts": counts, "tasks": tasks}

    def get(self, task_id: str) -> QueueTask:
        with self._condition:
            return self.tasks[self._index(task_id)]

    def _index(self, task_id: str) -> int:
        for index, task in enumerate(self.tasks):
            if task.id == task_id:
                return index
        raise KeyError("任务不存在")

    def _worker_loop(self) -> None:
        while True:
            with self._condition:
                self._condition.wait_for(
                    lambda: self._closed or (self.enabled and any(task.status == "waiting" for task in self.tasks))
                )
                if self._closed:
                    return
                task = next(task for task in self.tasks if task.status == "waiting")
                task.status = "running"
                task.stage = "准备处理"
                task.progress = 2
                task.started_at = _now()
            self._run_task(task)

    def _run_task(self, task: QueueTask) -> None:
        started = time.time()
        before = self._output_snapshot(task.source)
        command = self._task_command(task)
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUNBUFFERED"] = "1"
        creation_flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        try:
            process = subprocess.Popen(
                command,
                cwd=str(ROOT),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=creation_flags,
            )
            assert process.stdout is not None
            with process.stdout:
                for raw_line in process.stdout:
                    for line in re.split(r"[\r\n]+", raw_line):
                        line = line.strip()
                        if line:
                            self._append_log(task, line)
                            self._update_progress(task, line)
            return_code = process.wait()
            task.elapsed_seconds = round(time.time() - started, 1)
            self._collect_results(task, before)
            with self._condition:
                if return_code == 0 or self._is_verified_shutdown_crash(task, return_code):
                    task.status = "completed"
                    task.stage = "处理完成"
                    task.progress = 100
                    if return_code != 0:
                        self._append_log(
                            task,
                            f"[提示] 结果已完整生成；忽略模型运行库退出清理异常（退出码 {return_code}）",
                        )
                else:
                    task.status = "failed"
                    task.stage = "处理失败"
                    log_error = next(
                        (line for line in reversed(task.logs) if "[错误]" in line or "Error:" in line),
                        "",
                    )
                    task.error = log_error or f"处理进程异常退出（退出码 {return_code}）"
                task.completed_at = _now()
        except Exception as exc:
            with self._condition:
                task.elapsed_seconds = round(time.time() - started, 1)
                task.status = "failed"
                task.stage = "处理失败"
                task.error = str(exc)
                task.completed_at = _now()
                self._append_log(task, f"[错误] {exc}")

    @staticmethod
    def _is_verified_shutdown_crash(task: QueueTask, return_code: int) -> bool:
        """仅把“结果完整 + 完成日志 + 已知 CUDA 收尾码”视为成功。"""
        if return_code & 0xFFFFFFFF != WINDOWS_CUDA_SHUTDOWN_EXIT_CODE:
            return False
        if not task.result_paths or not all(Path(path).is_file() for path in task.result_paths):
            return False
        if any("[错误]" in line for line in task.logs):
            return False

        if task.source == "bilibili":
            return any("全部完成！" in line for line in task.logs)
        if task.source == "douyin":
            return any("抖音文案已保存到" in line for line in task.logs) and any(
                "结构化信息已保存到" in line for line in task.logs
            )
        if task.source in {"wechat", "woshipm"}:
            return any(line.startswith("Markdown:") for line in task.logs) and any(
                line.startswith("JSON:") for line in task.logs
            )
        return False

    @staticmethod
    def _task_command(task: QueueTask) -> list[str]:
        command = [sys.executable, "-u", str(MAIN_SCRIPT), task.value]
        if task.source in {"wechat", "woshipm"}:
            command.extend([
                "--max-images",
                str(task.max_images),
                "--image-filter",
                "none" if task.image_scope == "all" else "relevance",
            ])
        return command

    def _append_log(self, task: QueueTask, line: str) -> None:
        with self._condition:
            task.logs.append(line)
            if len(task.logs) > 400:
                del task.logs[:100]

    def _update_progress(self, task: QueueTask, line: str) -> None:
        stage = task.stage
        progress = task.progress
        if "获取视频信息" in line or "正在提取正文" in line or "正在提取正文和图片" in line:
            stage, progress = "解析链接", max(progress, 8)
        if "正在检查视频字幕" in line or "正在检查" in line:
            stage, progress = "检查字幕", max(progress, 12)
        if "正在下载视频直链" in line or "[下载] 正在下载" in line:
            stage, progress = "下载视频", max(progress, 18)
        percentages = re.findall(r"下载进度:\s*([\d.]+)%", line)
        if percentages:
            stage = "下载视频"
            progress = max(progress, 18 + int(float(percentages[-1]) * 0.32))
        if "正在提取音频" in line:
            stage, progress = "提取音频", max(progress, 53)
        if "正在分割音频" in line or "分割完成" in line:
            stage, progress = "音频分片", max(progress, 60)
        if "正在加载模型" in line or "模型加载完成" in line:
            stage, progress = "加载模型", max(progress, 66)
        match = re.search(r"\[转录\]\s*(\d+)/(\d+)", line)
        if match:
            current, total = int(match.group(1)), max(1, int(match.group(2)))
            stage = f"Whisper 转写 {current}/{total}"
            progress = max(progress, 68 + int(27 * current / total))
        match = re.search(r"\[图片\].*?(\d+)/(\d+)", line)
        if match:
            current, total = int(match.group(1)), max(1, int(match.group(2)))
            stage = f"分析图片 {current}/{total}"
            progress = max(progress, 12 + int(82 * current / total))
        if "文案已保存到" in line or line.startswith("Markdown:") or "结构化信息已保存" in line:
            stage, progress = "保存结果", max(progress, 97)
        with self._condition:
            task.stage = stage
            task.progress = min(progress, 99)

    def _source_output_root(self, source: str) -> Path:
        config = get_config()
        if source == "wechat":
            return (ROOT / config["WECHAT_OUTPUT_DIR"]).resolve() if not Path(config["WECHAT_OUTPUT_DIR"]).is_absolute() else Path(config["WECHAT_OUTPUT_DIR"])
        if source == "woshipm":
            return (ROOT / config["WOSHIPM_OUTPUT_DIR"]).resolve() if not Path(config["WOSHIPM_OUTPUT_DIR"]).is_absolute() else Path(config["WOSHIPM_OUTPUT_DIR"])
        if source == "douyin":
            return (ROOT / config["DOUYIN_OUTPUT_DIR"]).resolve() if not Path(config["DOUYIN_OUTPUT_DIR"]).is_absolute() else Path(config["DOUYIN_OUTPUT_DIR"])
        output = Path(config["OUTPUT_DIR"])
        return (ROOT / output).resolve() if not output.is_absolute() else output

    def _output_snapshot(self, source: str) -> dict[str, int]:
        root = self._source_output_root(source)
        if not root.exists():
            return {}
        paths = root.iterdir() if source == "bilibili" else root.rglob("*")
        return {
            str(path.resolve()): path.stat().st_mtime_ns
            for path in paths
            if path.is_file() and path.suffix.lower() in {".txt", ".md", ".json"}
        }

    def _collect_results(self, task: QueueTask, before: dict[str, int]) -> None:
        root = self._source_output_root(task.source)
        if not root.exists():
            return
        changed = []
        paths = root.iterdir() if task.source == "bilibili" else root.rglob("*")
        for path in paths:
            if not path.is_file() or path.suffix.lower() not in {".txt", ".md", ".json"}:
                continue
            key = str(path.resolve())
            if key not in before or path.stat().st_mtime_ns != before[key]:
                changed.append(path)
        changed.sort(key=lambda path: path.stat().st_mtime_ns, reverse=True)
        if not changed:
            return
        primary = next((path for path in changed if path.suffix.lower() == ".txt"), None)
        if task.source in {"wechat", "woshipm"}:
            primary = next((path for path in changed if path.name == "article.md"), primary)
        primary = primary or next((path for path in changed if path.suffix.lower() == ".md"), changed[0])
        try:
            content = primary.read_text(encoding="utf-8", errors="replace")
        except OSError:
            content = "结果文件已生成，但无法读取预览。"
        with self._condition:
            task.result_paths = [str(path.resolve()) for path in changed]
            task.result_name = primary.name
            task.result_content = content[:500_000]
            task.result_dir = str(primary.parent.resolve())


def create_app(queue: SequentialQueue | None = None) -> Flask:
    manager = queue or SequentialQueue()
    app = Flask(__name__, static_folder=str(WEB_DIR), static_url_path="/assets")
    app.config["QUEUE_MANAGER"] = manager

    @app.get("/")
    def index():
        return send_from_directory(WEB_DIR, "index.html")

    @app.get("/api/state")
    def state():
        return jsonify(manager.state())

    @app.post("/api/tasks")
    def add_task():
        try:
            data = request.get_json(silent=True) or {}
            task = manager.add(
                data.get("value", ""),
                image_scope=data.get("image_scope", ""),
                max_images=data.get("max_images", 20),
            )
            return jsonify({"task": task.public_dict()}), 201
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.post("/api/queue/start")
    def start_queue():
        manager.start()
        return jsonify(manager.state())

    @app.post("/api/queue/pause")
    def pause_queue():
        manager.pause()
        return jsonify(manager.state())

    @app.post("/api/queue/clear-finished")
    def clear_finished():
        manager.clear_finished()
        return jsonify(manager.state())

    @app.post("/api/tasks/<task_id>/move")
    def move_task(task_id: str):
        try:
            manager.move(task_id, (request.get_json(silent=True) or {}).get("direction", ""))
            return jsonify(manager.state())
        except (ValueError, KeyError) as exc:
            return jsonify({"error": str(exc)}), 400

    @app.post("/api/tasks/reorder")
    def reorder_tasks():
        data = request.get_json(silent=True) or {}
        try:
            manager.reorder(data.get("task_id", ""), data.get("target_id", ""))
            return jsonify(manager.state())
        except (ValueError, KeyError) as exc:
            return jsonify({"error": str(exc)}), 400

    @app.delete("/api/tasks/<task_id>")
    def remove_task(task_id: str):
        try:
            manager.remove(task_id)
            return jsonify(manager.state())
        except (ValueError, KeyError) as exc:
            return jsonify({"error": str(exc)}), 400

    @app.post("/api/tasks/<task_id>/open-folder")
    def open_folder(task_id: str):
        try:
            task = manager.get(task_id)
            if not task.result_dir or not Path(task.result_dir).exists():
                raise ValueError("结果目录尚未生成")
            if os.name == "nt":
                os.startfile(task.result_dir)  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["xdg-open", task.result_dir])
            return jsonify({"ok": True})
        except (ValueError, KeyError) as exc:
            return jsonify({"error": str(exc)}), 400

    return app


def main() -> None:
    port = int(os.environ.get("BILI2TEXT_WEB_PORT", "8765"))
    url = f"http://127.0.0.1:{port}"
    print("=" * 56)
    print("  多来源文案提取器 - 本地网页工作台")
    print(f"  浏览器地址: {url}")
    print("  任务会严格按队列顺序逐个执行")
    print("=" * 56)
    if os.environ.get("BILI2TEXT_NO_BROWSER") != "1":
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    create_app().run(host="127.0.0.1", port=port, threaded=True, use_reloader=False)


if __name__ == "__main__":
    main()
