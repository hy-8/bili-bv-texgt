const state = {
  queue: null,
  selectedId: "",
  activeTab: "content",
  draggedId: "",
  busy: false,
};

const elements = {
  form: document.querySelector("#task-form"),
  input: document.querySelector("#task-input"),
  addButton: document.querySelector("#add-button"),
  articleOptions: document.querySelector("#article-options"),
  imageScopes: [...document.querySelectorAll('input[name="image-scope"]')],
  imageLimit: document.querySelector("#image-limit"),
  maxImages: document.querySelector("#max-images"),
  formMessage: document.querySelector("#form-message"),
  queueList: document.querySelector("#queue-list"),
  queueSummary: document.querySelector("#queue-summary"),
  queueToggle: document.querySelector("#queue-toggle"),
  clearFinished: document.querySelector("#clear-finished"),
  progressSource: document.querySelector("#progress-source"),
  progressPercent: document.querySelector("#progress-percent"),
  progressTrack: document.querySelector(".progress-track"),
  progressBar: document.querySelector("#progress-bar"),
  progressStage: document.querySelector("#progress-stage"),
  progressElapsed: document.querySelector("#progress-elapsed"),
  resultName: document.querySelector("#result-name"),
  resultView: document.querySelector("#result-view"),
  copyResult: document.querySelector("#copy-result"),
  openFolder: document.querySelector("#open-folder"),
  tabs: [...document.querySelectorAll(".tab")],
  toast: document.querySelector("#toast"),
};

const statusLabels = {
  waiting: "等待中",
  running: "处理中",
  completed: "已完成",
  failed: "失败",
};

let toastTimer = 0;

function escapeHtml(value = "") {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function showToast(message) {
  window.clearTimeout(toastTimer);
  elements.toast.textContent = message;
  elements.toast.classList.add("show");
  toastTimer = window.setTimeout(() => elements.toast.classList.remove("show"), 2200);
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.error || "操作失败，请稍后重试");
  return payload;
}

function selectedTask() {
  return state.queue?.tasks.find((task) => task.id === state.selectedId) || null;
}

function articleSource(value) {
  if (/(?:https?:\/\/)?mp\.weixin\.qq\.com\//i.test(value)) return "wechat";
  if (/(?:https?:\/\/)?(?:www\.)?woshipm\.com\//i.test(value)) return "woshipm";
  return "";
}

let lastArticleSource = "";

function updateArticleOptions() {
  const source = articleSource(elements.input.value.trim());
  elements.articleOptions.hidden = !source;
  if (source && source !== lastArticleSource) {
    const defaultScope = source === "woshipm" ? "all" : "partial";
    const radio = elements.imageScopes.find((item) => item.value === defaultScope);
    if (radio) radio.checked = true;
  }
  lastArticleSource = source;
  const scope = elements.imageScopes.find((item) => item.checked)?.value || "partial";
  const partial = scope === "partial";
  elements.maxImages.disabled = !partial;
  elements.imageLimit.classList.toggle("disabled", !partial);
}

function chooseDefaultTask() {
  const tasks = state.queue?.tasks || [];
  if (!tasks.length) {
    state.selectedId = "";
    return;
  }
  if (tasks.some((task) => task.id === state.selectedId)) return;
  const running = tasks.find((task) => task.status === "running");
  const newestCompleted = [...tasks].reverse().find((task) => task.status === "completed");
  state.selectedId = (running || newestCompleted || tasks[0]).id;
}

function maybeFollowRunningTask(previousRunningId) {
  const runningId = state.queue?.running_id || "";
  if (runningId && runningId !== previousRunningId) state.selectedId = runningId;
}

function formatElapsed(seconds) {
  const value = Math.max(0, Math.round(Number(seconds) || 0));
  if (value < 60) return `${value} 秒`;
  const minutes = Math.floor(value / 60);
  const remain = value % 60;
  return `${minutes} 分 ${remain} 秒`;
}

function renderQueue() {
  const queue = state.queue;
  const tasks = queue?.tasks || [];
  const counts = queue?.counts || { waiting: 0, running: 0, completed: 0, failed: 0 };

  elements.queueSummary.textContent = tasks.length
    ? `${counts.waiting} 项等待 · ${counts.completed} 项完成${counts.failed ? ` · ${counts.failed} 项失败` : ""}`
    : "暂无任务";
  elements.queueToggle.disabled = !tasks.length || (!counts.waiting && !queue.enabled);
  elements.queueToggle.textContent = queue?.enabled ? "暂停队列" : "开始提取";
  elements.clearFinished.disabled = counts.completed + counts.failed === 0;

  if (!tasks.length) {
    elements.queueList.innerHTML = `
      <div class="queue-empty">
        <div>
          <strong>队列还是空的</strong>
          <p>在上方连续添加多个链接，再按需要调整顺序。</p>
        </div>
      </div>`;
    return;
  }

  elements.queueList.innerHTML = tasks.map((task, index) => {
    const waiting = task.status === "waiting";
    const stage = task.error || task.stage;
    return `
      <article class="task-card ${escapeHtml(task.status)} ${task.id === state.selectedId ? "selected" : ""}"
               data-task-id="${escapeHtml(task.id)}" draggable="${waiting}">
        <span class="task-index">${index + 1}</span>
        <div class="task-body">
          <div class="task-topline">
            <span class="source-badge ${escapeHtml(task.source)}">${escapeHtml(task.source_name)}</span>
            <span class="status-badge ${escapeHtml(task.status)}">${statusLabels[task.status] || task.status}</span>
          </div>
          <p class="task-value" title="${escapeHtml(task.value)}">${escapeHtml(task.display_value)}</p>
          ${task.image_setting ? `<p class="task-setting">图片：${escapeHtml(task.image_setting)}</p>` : ""}
          <div class="task-stage">
            <span>${escapeHtml(stage)}</span>
            <span class="mini-track"><span style="width:${Math.max(0, Math.min(100, task.progress))}%"></span></span>
            <span>${task.progress}%</span>
          </div>
        </div>
        <div class="task-tools" aria-label="调整任务">
          <button class="icon-button" type="button" data-action="up" title="上移" ${waiting ? "" : "disabled"}>↑</button>
          <button class="icon-button" type="button" data-action="down" title="下移" ${waiting ? "" : "disabled"}>↓</button>
          <button class="icon-button remove" type="button" data-action="remove" title="移除" ${task.status === "running" ? "disabled" : ""}>×</button>
        </div>
      </article>`;
  }).join("");
}

function emptyResult(title, description) {
  elements.resultView.className = "result-view empty-state";
  elements.resultView.innerHTML = `
    <div>
      <div class="empty-mark" aria-hidden="true">文</div>
      <strong>${escapeHtml(title)}</strong>
      <p>${escapeHtml(description)}</p>
    </div>`;
}

function renderProgress(task) {
  const progress = task?.progress || 0;
  elements.progressPercent.textContent = `${progress}%`;
  elements.progressBar.style.width = `${progress}%`;
  elements.progressTrack.setAttribute("aria-valuenow", String(progress));

  if (!task) {
    elements.progressSource.textContent = "选择队列中的任务查看";
    elements.progressStage.textContent = "等待任务";
    elements.progressElapsed.textContent = "严格按队列逐个处理";
    return;
  }

  elements.progressSource.textContent = `${task.source_name} · ${task.display_value}`;
  elements.progressStage.textContent = task.error || task.stage;
  if (task.status === "waiting") {
    const waitingIndex = state.queue.tasks.filter((item) => item.status === "waiting").findIndex((item) => item.id === task.id);
    elements.progressElapsed.textContent = `等待队列第 ${waitingIndex + 1} 位`;
  } else if (task.status === "running") {
    elements.progressElapsed.textContent = "正在独占处理，请保持页面开启";
  } else {
    elements.progressElapsed.textContent = `用时 ${formatElapsed(task.elapsed_seconds)}`;
  }
}

function renderResult(task) {
  elements.tabs.forEach((tab) => {
    const active = tab.dataset.tab === state.activeTab;
    tab.classList.toggle("active", active);
    tab.setAttribute("aria-selected", String(active));
  });
  elements.copyResult.disabled = !task?.result_content;
  elements.openFolder.disabled = !task?.result_dir;
  elements.resultName.textContent = task?.result_name || "处理完成后可直接在这里查看文案";

  if (!task) {
    emptyResult("还没有可查看的结果", "先把内容加入左侧队列，再点击“开始提取”。");
    return;
  }
  if (task.status === "failed" && state.activeTab === "content") {
    elements.resultView.className = "result-view";
    elements.resultView.innerHTML = `<div class="error-box"><strong>提取失败</strong><br>${escapeHtml(task.error || "请在运行日志中查看原因")}</div>`;
    return;
  }
  if (state.activeTab === "content") {
    if (!task.result_content) {
      const text = task.status === "completed" ? "结果文件已生成，但没有可预览的文本。" : "任务完成后，文案会显示在这里。";
      emptyResult(task.status === "waiting" ? "等待处理" : task.stage, text);
      return;
    }
    elements.resultView.className = "result-view";
    const preview = document.createElement("pre");
    preview.className = "content-preview";
    preview.textContent = task.result_content;
    elements.resultView.replaceChildren(preview);
    return;
  }
  if (state.activeTab === "files") {
    if (!task.result_paths?.length) {
      emptyResult("暂时没有结果文件", "任务处理完成后会列出生成的文件。 ");
      return;
    }
    elements.resultView.className = "result-view";
    elements.resultView.innerHTML = `<div class="file-list">${task.result_paths.map((path) => {
      const parts = path.split(/[\\/]/);
      return `<div class="file-item"><strong>${escapeHtml(parts.at(-1))}</strong><span>${escapeHtml(path)}</span></div>`;
    }).join("")}</div>`;
    return;
  }
  elements.resultView.className = "result-view";
  const logs = document.createElement("pre");
  logs.className = "log-preview";
  logs.textContent = task.logs?.length ? task.logs.join("\n") : "任务还没有产生运行日志。";
  elements.resultView.replaceChildren(logs);
  elements.resultView.scrollTop = elements.resultView.scrollHeight;
}

function render() {
  chooseDefaultTask();
  renderQueue();
  const task = selectedTask();
  renderProgress(task);
  renderResult(task);
}

async function refresh() {
  if (state.busy) return;
  const previousRunningId = state.queue?.running_id || "";
  try {
    state.queue = await api("/api/state");
    maybeFollowRunningTask(previousRunningId);
    render();
  } catch (error) {
    showToast(`无法连接本地服务：${error.message}`);
  }
}

async function mutate(path, options = {}) {
  state.busy = true;
  try {
    state.queue = await api(path, options);
    render();
  } finally {
    state.busy = false;
  }
}

elements.form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const value = elements.input.value.trim();
  elements.formMessage.textContent = "";
  if (!value) {
    elements.formMessage.textContent = "请输入链接或 BV号";
    elements.input.focus();
    return;
  }
  const body = { value };
  if (articleSource(value)) {
    const imageScope = elements.imageScopes.find((item) => item.checked)?.value || "partial";
    const maxImages = Number(elements.maxImages.value);
    if (imageScope === "partial" && (!Number.isInteger(maxImages) || maxImages < 1 || maxImages > 200)) {
      elements.formMessage.textContent = "部分图片的数量请输入 1 到 200 之间的整数";
      elements.maxImages.focus();
      return;
    }
    body.image_scope = imageScope;
    body.max_images = imageScope === "all" ? 0 : maxImages;
  }
  elements.addButton.disabled = true;
  try {
    const payload = await api("/api/tasks", { method: "POST", body: JSON.stringify(body) });
    elements.input.value = "";
    updateArticleOptions();
    elements.input.focus();
    state.selectedId = payload.task.id;
    await refresh();
    showToast("已加入队列，可以继续输入下一项");
  } catch (error) {
    elements.formMessage.textContent = error.message;
  } finally {
    elements.addButton.disabled = false;
  }
});

elements.input.addEventListener("input", updateArticleOptions);
elements.imageScopes.forEach((input) => input.addEventListener("change", updateArticleOptions));

elements.queueToggle.addEventListener("click", async () => {
  try {
    const action = state.queue?.enabled ? "pause" : "start";
    await mutate(`/api/queue/${action}`, { method: "POST" });
    showToast(action === "start" ? "队列已开始顺序处理" : "已暂停，当前任务不会被中断");
  } catch (error) {
    showToast(error.message);
  }
});

elements.clearFinished.addEventListener("click", async () => {
  try {
    await mutate("/api/queue/clear-finished", { method: "POST" });
  } catch (error) {
    showToast(error.message);
  }
});

elements.queueList.addEventListener("click", async (event) => {
  const card = event.target.closest(".task-card");
  if (!card) return;
  const taskId = card.dataset.taskId;
  const action = event.target.closest("button")?.dataset.action;
  if (!action) {
    state.selectedId = taskId;
    render();
    return;
  }
  try {
    if (action === "remove") {
      await mutate(`/api/tasks/${taskId}`, { method: "DELETE" });
    } else {
      await mutate(`/api/tasks/${taskId}/move`, {
        method: "POST",
        body: JSON.stringify({ direction: action }),
      });
    }
  } catch (error) {
    showToast(error.message);
  }
});

elements.queueList.addEventListener("dragstart", (event) => {
  const card = event.target.closest('.task-card[draggable="true"]');
  if (!card) return;
  state.draggedId = card.dataset.taskId;
  card.classList.add("dragging");
  event.dataTransfer.effectAllowed = "move";
});

elements.queueList.addEventListener("dragover", (event) => {
  const card = event.target.closest('.task-card[draggable="true"]');
  if (!card || card.dataset.taskId === state.draggedId) return;
  event.preventDefault();
  elements.queueList.querySelectorAll(".drop-target").forEach((item) => item.classList.remove("drop-target"));
  card.classList.add("drop-target");
});

elements.queueList.addEventListener("drop", async (event) => {
  const card = event.target.closest('.task-card[draggable="true"]');
  if (!card || !state.draggedId || card.dataset.taskId === state.draggedId) return;
  event.preventDefault();
  try {
    await mutate("/api/tasks/reorder", {
      method: "POST",
      body: JSON.stringify({ task_id: state.draggedId, target_id: card.dataset.taskId }),
    });
  } catch (error) {
    showToast(error.message);
  }
});

elements.queueList.addEventListener("dragend", () => {
  state.draggedId = "";
  elements.queueList.querySelectorAll(".dragging, .drop-target").forEach((item) => {
    item.classList.remove("dragging", "drop-target");
  });
});

elements.tabs.forEach((tab) => tab.addEventListener("click", () => {
  state.activeTab = tab.dataset.tab;
  renderResult(selectedTask());
}));

elements.copyResult.addEventListener("click", async () => {
  const content = selectedTask()?.result_content;
  if (!content) return;
  try {
    await navigator.clipboard.writeText(content);
    showToast("文案已复制");
  } catch {
    showToast("复制失败，请在文案中手动选择复制");
  }
});

elements.openFolder.addEventListener("click", async () => {
  const task = selectedTask();
  if (!task) return;
  try {
    await api(`/api/tasks/${task.id}/open-folder`, { method: "POST" });
  } catch (error) {
    showToast(error.message);
  }
});

refresh();
window.setInterval(refresh, 1000);
updateArticleOptions();
elements.input.focus();
