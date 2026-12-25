# CapsWriter Lite 开发与发布流程

本文记录本仓库 `desktop/`（CapsWriter Lite）一次完整改动的标准流程，
供后续维护者（包括 AI 协作者）照此执行，避免重复踩坑。

## 1. 先查现状，不猜

- 改之前先读相关代码，确认功能到底有没有、现有架构是什么
  （例如 Lite 是 Server-only 客户端：语音输入和文件转写都只是
  WebSocket Client，模型只在 Server 侧加载一次）。
- 能复用现有机制就复用：新功能优先走已有的 Server / 识别入口，
  不另起一套模型加载或协议。

## 2. 不加新依赖，除非必要

- 新依赖是 CI 和打包最大的风险源。优先用标准库、系统工具
  （如 ffmpeg 子进程）和已有依赖解决问题。
- 确实要加依赖时，先确认它在 Windows + Python 3.10 下有可用
  wheel、PyInstaller 能正确打包，再写代码。

## 3. 本地按 CI 环境验证，而不是按本地环境

这是本仓库最重要的一条教训：**本地能跑 ≠ CI 能过**。

- CI 环境：Windows、Python 3.10、依赖按 `desktop/requirements.txt`
  的锁定版本安装（例如 `websockets>=12,<13`）。
- 曾经的事故：代码用了新版 websockets 才有的
  `websockets.asyncio.server`，本地最新版测试全过，CI 的
  websockets 12 直接 `ModuleNotFoundError`，连挂四次。
- 做法：本地建一个与 CI 相同约束的虚拟环境
  （`pip install "websockets>=12,<13" "numpy==1.26.4"` 等），
  在里面跑测试；用到的第三方 API 先核对锁定版本的文档/源码，
  必要时写导入回退（如 `websockets.asyncio.server` →
  `websockets.server`）。

## 4. 新逻辑独立成模块并配单元测试

- 新功能写成 `desktop/` 下的独立模块（如 `file_transcribe.py`），
  UI（`app.py`）只做入口接线：托盘菜单、事件、线程。
- 模块逻辑配 `desktop/tests/test_<模块>.py` 单元测试，
  用假对象（如 FakeRecognizer）隔离 Server 和硬件，
  测试不依赖麦克风、模型和网络。
- 改完跑全部桌面测试：
  `PYTHONPATH=desktop:. python -m unittest discover -s desktop/tests -v`
  （CI 同款命令；本地缺 Windows 专属依赖时，至少保证新测试与
  不依赖硬件的测试通过，并说明哪些因环境缺失未跑。）

## 5. 发布必须走差分更新，只推代码不算交付

Lite 的更新走 GitHub Releases + electron-updater 差分更新
（`latest.yml` + NSIS blockmap）。**只 push 代码，用户点
「检查软件更新」是更新不到的。** 每次发布必须：

1. 升版本号：`package.json` 的 `version` 与
   `desktop/app.py` 的 `APP_VERSION` 同步修改。
2. 提交并推送到 master（CI 工作流
   `.github/workflows/build-capswriter-lite.yml` 在
   `desktop/**`、`package.json` 变更时自动触发）。
3. 盯 CI 直到成功，不要推完就不管。CI 失败先看失败步骤的
   真实日志（traceback），不要靠猜；修完重新推送再盯。
4. 确认 Release 已发布且资产齐全：
   `CapsWriter-Lite-<版本>-x64-Setup.exe`、`.exe.blockmap`、
   `latest.yml`、`update-performance.json`。
   发布标签由工作流按 `package.json` 版本生成，不要在工作流里
   写死版本号。

## 6. 汇报口径

- 报「完成」前区分三层：代码已推送 / CI 已通过 /
  Release 已发布 / 真机已验证。没验证的层级明说，
  不要用前一层冒充后一层。
- 功能有外部前提（如 m4a 解码需要 ffmpeg 在 PATH 或程序目录）
  要在交付时明说，并让程序在缺失时给出可操作的错误提示，
  而不是静默失败。

## 附：文件转写功能（v0.3.4）的做法示例

- 入口：托盘菜单「转写音频文件（m4a 等）…」多选文件，
  或把音频文件拖到程序/快捷方式图标上（命令行参数）。
- 解码：WAV 原生读取；m4a/mp3 等调用 ffmpeg 解码为
  16kHz 单声道 float32 PCM，无新 Python 依赖。
- 识别：60 秒一段发给现有 CapsWriter Server
  （`WsRecognizer.transcribe`），结果按时间戳写入同目录
  `.md` 文件。
- 验证：3 个新单元测试（解码重采样、分段、落盘）在
  websockets 12 环境下通过；CI 一次通过，v0.3.4 Release
  差分资产齐全。
