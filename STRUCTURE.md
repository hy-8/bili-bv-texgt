# 项目结构

```text
bili2text-new/
├── main.py                      # 统一命令行与交互入口
├── web_app.py                   # 本地网页服务与单任务顺序队列
├── web/                         # 简洁网页工作台
│   ├── index.html               # 输入、队列、进度与结果区域
│   ├── styles.css               # 响应式界面样式
│   └── app.js                   # 队列交互、排序、轮询与结果预览
├── source_detector.py           # B站 / 公众号 / 人人都是产品经理 / 抖音来源识别
├── config.py                    # 配置与输出目录
├── config.env                   # 本地配置和密钥（不提交）
├── config.env.example           # 可提交的配置模板
│
├── downloader.py                # B站 yt-dlp 下载
├── subtitle_fetcher.py          # B站字幕直取
├── audio_processor.py           # ffmpeg 音频提取、切片与校验
├── transcriber.py               # faster-whisper 语音转写
├── local_video.py               # 本地视频处理
├── translator.py                # 外语文案翻译
│
├── wechat_article_extractor.py  # 公众号正文、图片与 MiniMax 图片分析
├── woshipm_extractor.py         # 人人都是产品经理正文、图片与 MiniMax 全量读图
├── douyin_extractor.py          # 抖音公开直链下载与语音转写
│
├── tests/                       # 离线解析与来源路由测试
├── requirements.txt
├── start.bat                    # Windows 一键网页入口（加 cli 进入命令行）
├── export_cookies.bat           # B站 Cookie 辅助脚本
│
├── downloads/                   # 下载和处理中间文件（不提交）
│   ├── video/
│   │   ├── BVxxxxxxxxxx/
│   │   └── 抖音/视频ID/
│   ├── audio/
│   └── temp/
├── models/                      # Whisper 模型缓存（不提交）
└── outputs/                     # 文案结果（不提交）
    ├── BVxxxxxxxxxx.txt          # B站文案直接放在 outputs
    ├── 公众号/
    │   └── 时间_文章标题/
    │       ├── article.md
    │       ├── article.json
    │       └── images/
    ├── 人人都是产品经理/
    │   └── 时间_文章标题/
    │       ├── article.md
    │       ├── article.json
    │       └── images/
    └── 抖音/
        ├── 时间_视频ID_语音文案.txt
        └── 时间_视频ID_语音文案.json
```

## 路由逻辑

`main.py` 先调用 `source_detector.py` 判断输入：

1. `mp.weixin.qq.com` 进入公众号流程；
2. `woshipm.com` 进入人人都是产品经理流程；
3. `douyin.com` 或包含抖音链接的分享口令进入抖音流程；
4. BV号、B站链接进入原有 B站流程；
5. 存在的本地文件路径进入本地视频流程。

抖音默认从公开分享页取得 MP4 直链并下载，然后复用现有 ffmpeg + faster-whisper 流程提取视频中实际说出的内容。发布标题只作为元信息，不会冒充语音文案。

## 网页队列逻辑

`web_app.py` 只启动一个后台 worker。网页可以连续加入、移动、拖动或删除等待任务，但 worker 每次只会为一个任务启动独立的 `main.py` 子进程。当前任务结束并释放模型进程后，才会开始下一项，避免多个 Whisper 任务同时占用显存。

网页通过 `/api/state` 获取当前状态，并在任务结束后读取新生成的 TXT、Markdown 或 JSON 文件。B站结果直接读取 `outputs/`，公众号、人人都是产品经理与抖音分别读取各自的输出目录。
