# XPost — Archive X Posts as Markdown

[简体中文](README.md) | **English**

Save an X (Twitter) post and its media to your computer. Open the exported Markdown in Typora or another editor that supports local images to read the post and preview its images and GIFs. Downloaded MP4s are kept separately, so GIF settings do not affect their quality or audio.

![XPost 2.0 terminal screenshot showing the post URL prompt, export directory, and results](assets/terminal-screenshot.png)

*XPost 2.0 in use. The post link and local paths are redacted.*

## What you can export

| Content | Exported data |
| --- | --- |
| Posts and long posts | Original text, source link, post ID, author handle and numeric account ID, and publication time (UTC+08:00) |
| Attached X Articles | Title, cover, text, code blocks, and embedded media when X returns the required data |
| Still images | Requests the `orig` version first and falls back to `large` if needed |
| Videos and animated GIFs | Saves direct MP4 or GIF downloads. FFmpeg can turn an MP4 into a separate, silent GIF preview. |
| MP4 details | FFprobe reads the actual resolution, average frame rate, and bitrate of the downloaded file, separately from the GIF settings. |

Public mode is the default. Use `--login` for posts your own account is allowed to view, provided X returns the required data. The interactive terminal UI is currently in Simplified Chinese.

## Quick start

You need **Python 3.10 or later**; there are no third-party Python packages to install. On Windows, PowerShell in Windows Terminal is recommended. For GIF previews or video metadata, install [FFmpeg and FFprobe](https://ffmpeg.org/download.html) and add their executable directory to `PATH`. Neither is required to save MP4 files.

Clone the repository, or choose **Code → Download ZIP** on GitHub and extract it:

```powershell
git clone https://github.com/QQWY205656/xpost_get.git
Set-Location .\xpost_get
```

From the project root, check the version and start XPost:

```powershell
python --version
& '.\xpost.ps1' --version
& '.\xpost.ps1'
```

Paste a post URL, then enter an export directory. XPost creates it if needed. Press Enter without typing a path to use the current PowerShell directory. Open the Markdown file at the path printed in the terminal. If PowerShell blocks `.ps1` scripts, use `python -m xpost` or `py -3 -m xpost` from the project root with the same options.

## Common commands

Run these examples from the project root. The public `jack/status/20` post is a text-only test. To test video, use a video post you can access.

```powershell
# Export a public post to a chosen directory
& '.\xpost.ps1' 'https://x.com/jack/status/20' -o '.\exports'

# Use your own X session and skip the directory prompt
& '.\xpost.ps1' --login -o '.\exports'

# Enter a video post URL and preview only its first five seconds
& '.\xpost.ps1' -o '.\exports' --gif-seconds 5 --gif-max-edge 360 --gif-fps 8

# List all options
& '.\xpost.ps1' --help
```

- Passing a URL skips the directory prompt. Without `-o`, output goes to the current directory. Quote URLs that contain `&` or other shell metacharacters.
- `--gif-fps` defaults to `10` (range: `1–30`), and `--gif-max-edge` defaults to `480` pixels (range: `64–1920`). Omit `--gif-seconds` to preview the entire clip. These options affect only GIFs generated from MP4 files.
- `--timeout` sets a timeout in seconds for each network operation (default: `20`). `--no-banner` hides the interactive welcome screen.

### Using your X login session

With `--login`, XPost prompts for `auth_token` and `ct0` from the same browser session. Input is hidden. The cookies are used only for the authenticated request, are not written to the export, and are not sent with media requests. If X replaces or revokes the cookies, enter the current values on your next run. **Never put real cookies in command arguments, screenshots, GitHub issues, or repository files.** See the [detailed guide (Simplified Chinese)](使用说明.md).

## Output layout

```text
exports/
├── x_<post_id>.md
└── x_<post_id>_images/
    ├── 01.jpg
    ├── post-motion-01.mp4
    └── post-motion-01.gif
```

Media links in Markdown are relative. When moving or sharing an export, keep the `.md` file and its matching `_images` folder together and leave the folder name unchanged. **GIF previews are silent.** Open the linked MP4 for full playback and audio, when present. Text-only exports might not have a media folder.

## Limits and troubleshooting

- **Video quality:** XPost picks the highest advertised bitrate among directly downloadable MP4 variants returned by X. It does not rank by resolution or guarantee the original upload. HLS-only (`.m3u8`) videos are not supported. Check the local MP4 details in the export to see what was downloaded.
- **Export scope:** XPost does not batch-download profiles, replies, conversation threads, or quoted posts. Deleted or inaccessible posts and incomplete responses may prevent an export.
- **HTTP 404:** Check that the post is visible in your browser, then test a known public post using the same mode. A 404 can mean that X changed its page or endpoint; it does not necessarily mean your cookies expired. If you get a `429`, wait before retrying.
- **MP4 saved, but no GIF:** Run `ffmpeg -version` to check that FFmpeg is available. For a long clip, try setting `--gif-seconds`. If MP4 metadata is missing, check `ffprobe -version`.
- **Exit codes:** `0` means success; `1` means export failed; `2` means either an invalid argument or that Markdown was saved but some media failed to download or convert. Check the terminal message. `130` means canceled.

## Project layout

| Path | Purpose |
| --- | --- |
| `xpost.ps1`, `x_post_to_md.py` | PowerShell and Python launchers |
| `xpost/cli.py`, `xpost/ui.py` | CLI options, workflow, and terminal UI |
| `xpost/fetcher.py`, `xpost/models.py` | Post retrieval, parsing, data models, and errors |
| `xpost/media.py`, `xpost/exporter.py` | Media downloads, GIF conversion, and Markdown export |
| `assets/` | Terminal screenshot and design assets. XPost currently has no web UI. |
| [使用说明.md](使用说明.md) | Detailed guide, including login mode, options, and troubleshooting (Simplified Chinese) |

Only archive content you are allowed to access and save. Respect the original author's rights and privacy when sharing exports.
