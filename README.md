# Stealth Reader

一个简洁的电子书阅读器，支持 TXT 和 EPUB 格式，集成 MiniMax 文本转语音功能。

> **开发说明**：本项目使用 **MiniMax-M2** AI 助手开发完成。

## 快速开始

### Mac 用户
双击 `启动StealthReader.command` 文件即可启动。

### Windows 用户
双击 `启动StealthReader.bat` 文件即可启动。

> 首次运行会自动创建虚拟环境并安装依赖（约 1-2 分钟），请耐心等待。

## 功能特性

- 📖 支持 TXT 和 EPUB 格式电子书
- 🔇 隐藏式窗口设计，最小化干扰
- 🔊 集成 MiniMax 文本转语音功能
- 🎤 支持音色克隆
- 🎨 支持格式同步（从剪贴板复制格式）
- 📝 详细的日志系统

## 系统要求

- Python 3.8 或更高版本
- macOS 或 Windows
- 网络连接（用于文本转语音功能）

## 详细说明

详细使用说明请查看 `使用说明.txt` 文件。

## 文件结构

```
WORD透明电子书阅读器/
├── main.py                          # 主程序
├── requirements.txt                 # 依赖包列表
├── 启动StealthReader.command        # Mac 启动脚本
├── 启动StealthReader.bat           # Windows 启动脚本
├── 使用说明.txt                     # 详细使用说明
└── README.md                        # 本文件
```

## 许可证

本项目遵循原始项目的许可证。
