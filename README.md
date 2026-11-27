# VertexViewer

仍在测试阶段哦，去 b 站关注我看群号哦

[B 站主页 · 河豚潘喵](https://space.bilibili.com/430029253)

<img src="assets/about-vertexviewer.png" alt="VertexViewer 软件图标" width="96">

VertexViewer 是一款在Windows平台的Uemodel模型查看器，可以在本机浏览游戏资产、预览角色动作，把模型和骨骼动画导入 Blender Ue等工具

## 开始使用

1. 打开 VertexViewer，在首次向导中选择游戏或本地模型目录
2. 为不同游戏建立独立档案，内置示例为《Delta Force》
3. 如果游戏数据需要 AESKey，按提示选择自己保管的密钥文件
4. 在模型库选择模型，使用「导出 GLB」或长按模型，将文件拖到文件夹或支持导入的编辑器

## 可以做什么

- **模型与材质**　浏览网格、贴图和材质，调整灯光、背景颜色或背景图
- **角色与动作**　预览骨骼动画，以及资产提供的道具、特效和音效
- **改枪与检视**　按游戏文本查找武器和配件，查看挂点、皮肤及第一人称检视动作
- **导出与诊断**　导出 OBJ 或 GLB，在设置中选择骨骼导出、查看渲染设备或生成诊断报告

不同游戏支持的功能取决于资产格式、可用映射和动画数据

## 从源码构建

在 Windows x64 上安装 Python 3.12 和 .NET 10 SDK，在仓库根目录执行

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\build-source.ps1 -PythonExe .\.venv\Scripts\python.exe -RebuildAnimation -Format SingleFile
```

单文件程序生成在 `dist/VertexViewer.exe`，也可以在构建动画组件后用 `.\.venv\Scripts\python.exe __main__.py` 从源码启动

[源码与构建说明](README-source.md) · [GLB 导出](docs/GLB导出.md) · [发送到 Blender](docs/发送到Blender.md)

 ## 本工具永久免费，仅供学习研究使用，请勿用于非法用途

[项目许可证](LICENSE)
