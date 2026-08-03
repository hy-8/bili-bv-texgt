# bili2text-new 📺📝

一个入口处理多种内容来源：输入 B站、微信公众号、人人都是产品经理或抖音链接，自动识别来源并提取可阅读文案；也可以转写本地视频。

## 支持内容

| 来源 | 默认处理方式 | 文案输出位置 |
| --- | --- | --- |
| B站 | 有字幕时直接取字幕；无字幕时下载视频并用 faster-whisper 转写 | `outputs/` |
| 微信公众号 | 提取正文、作者、发布时间、摘要和图片列表；有 MiniMax Key 时可分析图片信息 | `outputs/公众号/` |
| 人人都是产品经理 | 提取正文、作者、发布时间、摘要和图片列表；有 MiniMax Key 时默认全量读图 | `outputs/人人都是产品经理/` |
| 抖音 | 下载视频并用 faster-whisper 提取视频里实际说出的内容 | `outputs/抖音/` |
| 本地视频 | 提取音频并用 faster-whisper 转写，日语/英语可翻译为中文 | `outputs/` |

所有下载的视频都放在 `downloads/video/`。抖音视频位于其下的 `抖音/` 子目录，不会混入最终文案目录。

## 功能特点

- 本地网页工作台：一个输入框连续添加任务，提交后自动清空，可继续输入下一项。
- 顺序队列：支持上移、下移和拖动排序，任何时刻只处理一个任务，避免并行占满显存。
- 进度与结果：网页中直接查看当前阶段、完成比例、最终文案、结果文件和运行日志。
- 一个提取入口：B站 BV号、公众号、人人都是产品经理链接和抖音分享口令会自动识别来源。
- 自动判断来源，不需要分别记住多个脚本。
- B站支持字幕直取、多P下载、音频分割和 GPU 加速转写。
- 公众号支持正文结构、图片 URL/Alt 信息、图片下载和可选的 MiniMax 图片理解。
- 人人都是产品经理支持正文、作者、时间、摘要、图片列表，并默认用 MiniMax 全量分析正文图片。
- 抖音优先使用公开分享页中的 MP4 直链下载，失败时再使用 yt-dlp/Cookie，然后做语音转写。
- `.txt` 适合直接阅读，公众号、人人都是产品经理与抖音同时保留 `.json` 结构化信息。

## 安装

需要 Python 3.10+ 与 ffmpeg。公众号和抖音的纯网页文案提取不依赖 ffmpeg；视频下载、合并或语音转写需要它。

```powershell
git clone https://github.com/hy-8/bili-bv-texgt.git
cd bili-bv-texgt

python -m venv .env
.env\Scripts\activate
pip install -r requirements.txt
```

Windows 安装 ffmpeg：

```powershell
winget install ffmpeg
# 或：scoop install ffmpeg
```

## 使用

### 本地网页工作台（推荐）

双击 `start.bat`，程序会自动打开：

```powershell
http://127.0.0.1:8765
```

使用方法：

1. 粘贴一个链接或 BV号，按 Enter 或点击“加入队列”；输入框会自动清空并继续聚焦。
2. 继续添加其他内容，使用箭头或拖动调整等待任务的顺序。
3. 点击“开始提取”，任务会严格逐个执行。
4. 在右侧查看实时进度；完成后可直接复制文案或打开结果文件夹。

“暂停队列”只会阻止下一个任务启动，不会中断当前正在转写的任务。关闭网页不会终止后台任务，但不要关闭运行 `start.bat` 的窗口。

网页输入支持：

- `BV1xx411c7mD` 或完整 B站链接
- `https://mp.weixin.qq.com/s/...`
- `https://www.woshipm.com/...`
- 抖音 App 复制出的整段分享口令（程序会自动取出其中的链接）

### 命令行模式

原有命令行功能全部保留：

```powershell
python main.py
# 或双击/运行
start.bat cli
```

命令行交互模式还支持本地视频绝对路径。

### 直接命令

```powershell
# B站：字幕优先，必要时下载转写
python main.py BV1xx411c7mD

# 微信公众号：正文 + 图片列表
python main.py "https://mp.weixin.qq.com/s/..."

# 公众号：下载图片，并在配置了 MiniMax 时分析图片
python main.py "https://mp.weixin.qq.com/s/..." --download-images --image-input data-url

# 公众号：只提正文和图片列表，不调用模型
python main.py "https://mp.weixin.qq.com/s/..." --analyze-images never

# 人人都是产品经理：默认全量读图，不智能筛选
python main.py "https://www.woshipm.com/evaluating/6437903.html"

# 人人都是产品经理：只提正文和图片列表，不调用模型
python main.py "https://www.woshipm.com/evaluating/6437903.html" --analyze-images never

# 抖音：默认下载视频并提取视频中实际说出的语音文案
python main.py "https://v.douyin.com/..."

# 仅查看发布标题/描述（这不是视频语音文案）
python main.py "https://v.douyin.com/..." --douyin-mode caption

# 指定 Whisper 模型
python main.py "https://v.douyin.com/..." --douyin-mode transcribe --model medium

# 本地视频
python main.py --local "D:/videos/example.mp4"

# 环境检查
python main.py --check
```

### 其他 B站参数

```powershell
python main.py --subtitle BV1xx411c7mD
python main.py --info BV1xx411c7mD
python main.py --download BV1xx411c7mD
python main.py BV1xx411c7mD --page 1-3
python main.py BV1xx411c7mD --prompt "以下是关于机器学习的中文演讲。"
```

## 输出结构

```text
bili2text-new/
├── outputs/
│   ├── BVxxxxxxxxxx.txt             # B站文案
│   ├── 本地视频名.txt                # 本地视频文案
│   ├── 公众号/
│   │   └── 时间_文章标题/
│   │       ├── article.md           # 正文、元信息和图片信息
│   │       ├── article.json         # 结构化结果
│   │       └── images/              # 使用 --download-images 时生成
│   ├── 人人都是产品经理/
│   │   └── 时间_文章标题/
│   │       ├── article.md           # 正文、元信息和图片信息
│   │       ├── article.json         # 结构化结果
│   │       └── images/              # 使用 --download-images 时生成
│   └── 抖音/
│       ├── 时间_视频ID_语音文案.txt  # 视频中实际说出的内容
│       └── 时间_视频ID_语音文案.json # 结构化元信息
└── downloads/
    ├── video/
    │   ├── BVxxxxxxxxxx/
    │   └── 抖音/视频ID/
    ├── audio/
    └── temp/
```

## 配置

复制 `config.env.example` 为 `config.env`。`config.env` 可能包含密钥和 Cookie，已被 Git 忽略。

```env
WHISPER_MODEL=medium
WHISPER_DEVICE=auto
WHISPER_COMPUTE_TYPE=auto
SLICE_LENGTH=45

# B站可选
# BILIBILI_COOKIE=your_cookie_here

# 公众号图片分析可选；不填仍能提正文和图片链接
# MINIMAX_API_KEY=sk-your_key_here
MINIMAX_BASE_URL=https://api.minimax.chat/v1
MINIMAX_MODEL=MiniMax-M3

# 人人都是产品经理文案输出目录
# WOSHIPM_OUTPUT_DIR=outputs/人人都是产品经理

# 抖音可选；遇到登录/风控时使用
# DOUYIN_BROWSER_COOKIES=chrome
# DOUYIN_COOKIE=your_cookie_here
```

### Cookie 文件

- B站：把 Netscape 格式 Cookie 保存为项目根目录的 `cookies.txt`。
- 抖音：优先保存为 `douyin_cookies.txt`；没有该文件时也会尝试共用 `cookies.txt`。
- 两个文件都不会被提交到 Git。

## 抖音文案指什么

本工具中的“抖音文案”指视频里实际说出的内容，不是发布者填写的标题或标签。默认流程是：

1. 从公开分享页读取真实 MP4 地址；
2. 下载视频到 `downloads/video/抖音/视频ID/`；
3. 用 ffmpeg 提取音频；
4. 用 faster-whisper 生成语音文案；
5. 保存到 `outputs/抖音/`。

发布标题只作为转写提示并保留在 JSON 元信息中，不能代替语音文案。若公开直链和 yt-dlp 都无法下载，程序会明确报失败；此时需要配置 `douyin_cookies.txt`，不会再生成一个只有标题的 `.txt` 冒充最终文案。

## Whisper 模型建议

| 模型 | 速度 | 中文准确度 | 典型显存 |
| --- | --- | --- | --- |
| tiny | 最快 | 较低 | ~1GB |
| small | 快 | 较好 | ~2GB |
| medium | 中等 | 很好 | ~5GB |
| large | 慢 | 最好 | ~10GB |

GPU 可选依赖：

```powershell
pip install nvidia-cublas-cu12 nvidia-cudnn-cu12
```

## 常见问题

### 抖音读取或下载失败

先在浏览器中确认链接可以打开，再导出登录后的 Cookie 为 `douyin_cookies.txt`。也可在 `config.env` 中设置 `DOUYIN_BROWSER_COOKIES=chrome`，但浏览器占用 Cookie 数据库时自动读取可能失败，手动导出通常更稳定。

### 公众号网页限制自动访问

微信可能返回访问验证页。换到能正常打开文章的网络环境后重试；图片分析不是正文提取的必需条件，缺少 MiniMax Key 时仍会输出正文和图片链接。

### `cublas64_12.dll` 找不到

安装上面的 NVIDIA 依赖；如果 CUDA 加载失败，程序会自动回退到 CPU。

### ffmpeg 找不到

运行 `python main.py --check` 检查，并确保 ffmpeg 已加入系统 PATH。

### 网页没有自动打开

确认 `start.bat` 窗口仍在运行，然后在浏览器手动访问 `http://127.0.0.1:8765`。如果端口被占用，可先设置 `BILI2TEXT_WEB_PORT` 环境变量再启动。

## 使用须知

请只处理你有权访问和使用的内容，遵守平台规则、版权法律与创作者授权范围。

## 许可证

MIT License
