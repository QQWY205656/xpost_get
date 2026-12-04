# XPost — X 推文转 Markdown

**简体中文** | [English](README.en.md)

把单条 X（Twitter）推文和它的媒体归档到本地。用 Typora 或其他支持本地图片的 Markdown 编辑器，可以直接查看正文、图片和 GIF 预览；原 MP4 另存，画质和声音不受 GIF 设置影响。

![XPost 2.0 终端截图：输入推文链接、选择导出目录、查看导出结果](assets/terminal-screenshot.png)

*XPost 2.0 的实际终端界面。截图中的链接和本地路径已遮挡。*

## 能导出什么

| 内容 | 导出结果 |
| --- | --- |
| 推文和长推文 | 原文、原链接、推文 ID、作者用户名及数字用户 ID、发布时间（北京时间） |
| 附带的 X Articles | 当 X 返回可解析数据时，导出标题、封面、正文、代码块和内嵌媒体 |
| 静态图片 | 优先请求 X 的 `orig` 版本，不可用时回退到 `large` |
| 视频和动图 | 下载原始直链 MP4 或 GIF；用 FFmpeg 从 MP4 生成独立的无声 GIF 预览 |
| MP4 参数 | 用 FFprobe 读取本地文件的实际分辨率、平均帧率和码率，与 GIF 预览参数分开显示 |

默认免登录；也可以用 `--login` 访问自己的账号有权查看、且 X 向脚本返回了所需数据的推文。交互模式会显示欢迎界面、导出进度和结果摘要。

## 快速开始

需要 **Python 3.10+**，无需 `pip install`。推荐在 Windows Terminal 中打开 PowerShell。若要生成 GIF 或读取视频参数，请安装 [FFmpeg](https://ffmpeg.org/download.html) 和 FFprobe，并把可执行文件所在目录加入 `PATH`。不安装这两个工具也可以下载 MP4。

可以克隆项目，或在仓库页面选择 **Code → Download ZIP** 并解压到本地：

```powershell
git clone https://github.com/QQWY205656/xpost_get.git
Set-Location .\xpost_get
```

在项目根目录检查版本并启动：

```powershell
python --version
& '.\xpost.ps1' --version
& '.\xpost.ps1'
```

启动后，粘贴一条推文链接，再输入导出目录。目录不存在时会自动创建；直接回车使用 **PowerShell 当前目录**。完成后，按终端显示的路径打开 Markdown。若系统不允许执行 `.ps1`，在项目根目录运行 `python -m xpost`，或用 `py -3 -m xpost`；参数相同。

## 常用命令

以下示例在项目根目录运行。`jack/status/20` 是纯正文测试；测试视频时请换成一条你可访问的含视频推文。

```powershell
# 导出一条公开推文到指定目录
& '.\xpost.ps1' 'https://x.com/jack/status/20' -o '.\exports'

# 使用自己的登录态，导出目录已指定
& '.\xpost.ps1' --login -o '.\exports'

# 交互输入视频推文链接，只生成前 5 秒的 GIF 预览
& '.\xpost.ps1' -o '.\exports' --gif-seconds 5 --gif-max-edge 360 --gif-fps 8

# 查看当前版本的全部参数
& '.\xpost.ps1' --help
```

- 直接传入链接时不询问导出目录，未指定 `-o` 就保存到当前目录。带 `&` 等字符的分享链接作为命令参数时，请用引号包起来。
- `--gif-fps` 默认 `10`（可选 `1–30`）；`--gif-max-edge` 默认 `480` 像素（可选 `64–1920`）；不传 `--gif-seconds` 则转换整段。以上参数只影响从 MP4 生成的 GIF。
- `--timeout` 是单次网络操作的超时秒数，默认 `20`；`--no-banner` 隐藏交互欢迎界面。

### 使用登录态

运行 `--login` 时，脚本会在交互终端提示粘贴同一浏览器会话的 `auth_token` 和 `ct0`。Cookie 输入不回显，仅用于本次请求，不会写入导出文件，也不会附带在媒体请求中。Cookie 更新或失效后需要重新输入。**不要把实际 Cookie 放进命令行、截图、GitHub Issue 或仓库文件。** 详细步骤见 [使用说明](使用说明.md)。

## 导出结果

```text
exports/
├── x_<推文ID>.md
└── x_<推文ID>_images/
    ├── 01.jpg
    ├── post-motion-01.mp4
    └── post-motion-01.gif
```

Markdown 使用相对路径引用附件。移动或分享时，把 `.md` 和同名 `_images` 文件夹一起移动，并保持文件夹名称不变。**GIF 预览无声**；要看原画质或听声音，请打开 Markdown 中链接的 MP4。只有正文时不一定有媒体文件夹。

## 限制与排查

- **画质**：在 X 本次返回的可直链 MP4 中，选择**标注码率最高**的一档，不按分辨率排序，也不保证是上传原片。不支持只有 HLS（`.m3u8`）地址的视频。要确认实际画质，查看导出文档里的「原始 MP4 参数」。
- **内容范围**：不批量抓取账号主页、回复、整串对话或引用推文。已删除、账号无权查看或接口未返回完整数据的推文可能无法导出。
- **HTTP 404**：先确认浏览器还能看到目标推文，再用相同模式试一条已知可见的公开推文。404 不一定是 Cookie 过期，也可能是 X 页面或登录接口变化。`429` 表示请求受限，应稍后再试。
- **有 MP4，没有 GIF**：运行 `ffmpeg -version` 确认 FFmpeg 可用；长视频建议设置 `--gif-seconds`。视频参数缺失时，用 `ffprobe -version` 检查 FFprobe。
- **退出码**：`0` 全部成功；`1` 导出失败；`2` Markdown 已保存但有媒体下载/转换失败，或命令参数无效（以终端提示为准）；`130` 已取消。

## 项目结构

| 路径 | 用途 |
| --- | --- |
| `xpost.ps1`、`x_post_to_md.py` | PowerShell 和 Python 启动入口 |
| `xpost/cli.py`、`xpost/ui.py` | 参数、交互流程和终端界面 |
| `xpost/fetcher.py`、`xpost/models.py` | 推文请求、解析、数据模型和错误定义 |
| `xpost/media.py`、`xpost/exporter.py` | 媒体下载、GIF 转换和 Markdown 导出 |
| `assets/` | 终端截图与设计素材；项目当前只提供命令行界面 |
| [使用说明.md](使用说明.md) | 详细操作、登录态设置、参数和故障排查 |

请仅归档你有权访问和保存的内容，转发或公开发布时注意原作者的版权与隐私。
