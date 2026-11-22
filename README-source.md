# VertexViewer 源码与构建

此版本为 `1.0+2026-11-22.app-icon.1`，关于页、Windows 窗口和 EXE 共用同一款蓝色像素图标

## 源码目录

| 目录 | 内容 |
| --- | --- |
| `app/` | PySide6 界面、游戏档案向导、预览与拖动导出 |
| `core/` | 本地游戏数据读取、名称索引、网格、材质与动画 |
| `render/`、`exporters/` | OpenGL 着色器、模型与动画导出 |
| `assets/` | 应用图标、字体、向导与感谢页资源、音频解码器、动画所需原生库 |
| `tools/animation_bridge/` | C# 动画桥接器、编译用 SDK 和程序集校验值 |
| `third_party/` | CUE4Parse 原生组件和 FluentPy 源码快照，许可证随对应组件保存 |
| `tests/`、`tools/` | 回归测试、资源维护与验证工具 |

## 构建和运行

使用 Windows x64、Python 3.12 和 .NET 10 SDK，首次构建执行 [README 中的三条命令](README.md#从源码构建)

构建脚本会校验动画 SDK，编译 Windows x64 动画组件，运行 Python 测试，再调用 PyInstaller 打包

| 构建参数 | 输出 |
| --- | --- |
| `-Format SingleFile` | `dist/VertexViewer.exe` |
| `-Format Portable` | `dist/VertexViewer/VertexViewer.exe`，分发整个目录 |
| `-Format Both` | 同时生成上述两种版本 |

首次构建或修改 C# 代码后使用 `-RebuildAnimation`，日常修改 Python 后可以直接从源码运行

```powershell
.\.venv\Scripts\python.exe __main__.py
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

游戏安装目录和密钥在自己的电脑上选择，个人配置和索引位于 `%LOCALAPPDATA%\VertexViewer`
