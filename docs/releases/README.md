# 赛马娘育成助手 v0.1.1 发布文件

更新日期：2026-12-30

本目录包含便携运行时构建脚本生成的 Windows x64 分发文件。

## 文件说明

- `UmaTrainingAssistant-Setup-0.1.1-x64.exe`：一键安装程序。安装并创建快捷方式，随后启动引导程序准备运行环境。
- `UmaBootstrap.exe`：独立引导程序，负责读取发布清单、下载、断点续传、SHA-256 校验、解压、自检和版本切换。
- `app-runtime-0.1.1.zip`：包含 CPython 运行时、全部 Python 依赖、应用源码、内置 OCR 脚本、技能／白色因子目录及本地卡图与头像资源。
- `release-manifest.json`：描述运行时包版本、大小、SHA-256、自检文件和启动入口。
- `SHA256SUMS.txt`：本目录发布文件的 SHA-256 校验和。
- `RELEASE_NOTES.md`：本版本更新内容。

## 安装与升级

1. 运行 `UmaTrainingAssistant-Setup-0.1.1-x64.exe`。
2. 安装完成后，快捷方式会启动 `UmaBootstrap.exe`，从本仓库 `v0.1.1` GitHub Release 下载并校验 `release-manifest.json` 与 `app-runtime-0.1.1.zip`。
3. 引导程序验证资源和运行时自检通过后切换至 `0.1.1`；旧版本的运行环境不会被继续复用。
4. 用户数据默认保存在 `%LOCALAPPDATA%\Programs\UmaTrainingAssistant\data`，升级和常规卸载均会保留该目录。

在本地或离线环境测试时，应将 `release-manifest.json` 与 `app-runtime-0.1.1.zip` 放在同一目录，并让 `UmaBootstrap.exe` 使用该本地清单。

## 发布前注意事项

- 向 GitHub Releases 发布时，标签应使用 `v0.1.1`，并同时上传 `release-manifest.json` 和 `app-runtime-0.1.1.zip`；安装器已内置该标签的下载地址。
- 安装器当前未签名，窗口可能触发 SmartScreen 提示。正式分发前建议配置 Authenticode 签名。
- 完整测试结果：156 项自动化测试通过。

