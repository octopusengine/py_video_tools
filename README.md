# Video Python tools

This folder contains simple helper tools for working with video through Python and FFmpeg.

## Basic layout

- Input videos are usually placed in `./src`.
- Outputs are usually saved to `./new`.
- Generated thumbnails can also be saved to `./new_thumb`, depending on the command or configuration.
- A local FFmpeg binary is included in the project:

```text
tools/ffmpeg-npm/node_modules/@ffmpeg-installer/win32-x64/ffmpeg.exe
```

## Linux setup

On Linux, install FFmpeg through your distribution package manager:

```bash
# Debian / Ubuntu
sudo apt update
sudo apt install ffmpeg

# Fedora
sudo dnf install ffmpeg

# Arch Linux
sudo pacman -S ffmpeg
```

Check that both FFmpeg and FFprobe are available:

```bash
ffmpeg -version
ffprobe -version
```

Then update the `ffmpeg` field in `video_transform.json`, `video_splitter.json`, or any custom setup JSON. If FFmpeg is in `PATH`, this is enough:

```json
"ffmpeg": "ffmpeg"
```

You can also use the full path, for example:

```json
"ffmpeg": "/usr/bin/ffmpeg"
```

For `video_analyze.py`, the optional `ffprobe` mode also expects `ffprobe` to be available from `PATH`:

```bash
ANALYZE_USE_FFPROBE=1 python video_analyze.py
```

The tools are prepared for everyday work with unusual file names: spaces, diacritics, apostrophes, dashes, various symbols, or emoji in video names. Paths are passed to FFmpeg as separate arguments, not as manually concatenated command text, so names such as `Step Into the Magic of Venice’s Secret Festival! - AI Short Film.mp4` or `xBeyond the Black Mirrors ✨ A Steampunk Fairytale.mp4` are fine.

## video_analyze.py

`video_analyze.py` scans files in the `src` folder and writes a text overview to `report.txt`.

Typical usage:

```powershell
python video_analyze.py
```

What it does:

- reads all files from `src`, including files in subfolders;
- writes one combined report to `report.txt`;
- for each file, prints the name, extension, guessed type from the extension, size, and last modified time;
- adds a file fingerprint: a full `sha256` for smaller files, or a quick fingerprint from the beginning and end of large files;
- prints the first 32 bytes of the file as a hex/ascii header;
- does not run `ffprobe` by default, because it can crash on some files;
- without `ffprobe`, tries to read basic MP4 or AVI metadata with its own parser, such as container details, boxes, streams, codec, resolution, duration, FPS, or audio parameters;
- if the `src` folder does not exist or is empty, writes that information to `report.txt`.

Optional `ffprobe` mode:

```powershell
$env:ANALYZE_USE_FFPROBE = "1"
python video_analyze.py
```

When `ANALYZE_USE_FFPROBE=1`, the tool tries to use `ffprobe` from `PATH` and add more detailed metadata for the container, streams, and chapters. If `ffprobe` is not available or fails, the report records the error and continues with the fallback analysis.

## video_splitter.py

`video_splitter.py` splits videos into roughly equal parts according to `video_splitter.json`.

Typical usage:

```powershell
python video_splitter.py
```

Dry run without creating videos:

```powershell
python video_splitter.py --dry-run
```

What it does:

- reads videos from `source_dir`, default `src`;
- saves parts to `output_dir`, default `new`;
- the default number of parts is `2`;
- names outputs as the original name plus `_01`, `_02`, for example `film_01.mp4`, `film_02.mp4`;
- for 3 or more parts, uses the same numbering pattern, for example `_01`, `_02`, `_03`;
- cuts without re-encoding through `-c copy`, so it is fast;
- cuts can be slightly imprecise because FFmpeg may use the nearest keyframe;
- can filter video extensions;
- `input_files` can limit the run to specific files only;
- writes first to `output_dir/_tmp/*.partial.mp4` and creates the final file only after verification;
- for MP4 outputs, checks that `moov` metadata is present, so an interrupted run does not leave a broken file marked as finished.

## video_splitter.json

Current `video_splitter.json`:

```json
{
  "source_dir": "src_split",
  "output_dir": "new_split",
  "parts": 3,
  "overwrite": false,
  "ffmpeg": "tools/ffmpeg-npm/node_modules/@ffmpeg-installer/win32-x64/ffmpeg.exe",
  "input_files": [],
  "video_extensions": [
    ".mp4",
    ".mov",
    ".m4v",
    ".mkv",
    ".avi",
    ".webm",
    ".wmv"
  ]
}
```

Most important fields:

- `parts`: how many parts each video is split into, for example `2`, `3`, `4`;
- `overwrite`: `false` means existing finished outputs are not overwritten;
- `input_files`: an empty array means all videos in `source_dir` are processed; when filled, only the listed files are processed;
- `video_extensions`: extensions that should be treated as video files.

## video_transform.py

`video_transform.py` converts input videos from `src` to the `new` output folder according to settings in `video_transform.json` or another JSON file passed on the command line.

Typical usage:

```powershell
python video_transform.py
```

What it does:

- takes only files that start with the configured prefix; the default prefix is `x`;
- names the output without that prefix, for example `src/xMy video.mp4` becomes `new/My video.mp4`;
- converts video through FFmpeg using configured video/audio/container parameters;
- the default output extension is `.mp4`;
- can show conversion progress;
- runs a short FFmpeg self-test before conversion;
- uses a temporary folder, `new/_tmp`;
- checks whether the output drive has a reasonable amount of free space;
- before conversion, can detect unreadable MP4 files without `moov` metadata;
- if the target file exists and `overwrite` is `false`, skips the file.

Useful options:

```powershell
python video_transform.py --dry-run
python video_transform.py --self-test-only
python video_transform.py setup2.json
```

Configuration is mainly in `video_transform.json`:

- `source_dir`: input folder, default `src`;
- `output_dir`: output folder, default `new`;
- `input_prefix`: input file prefix, default `x`;
- `output_extension`: output extension, default `.mp4`;
- `overwrite`: whether to overwrite existing outputs;
- `ffmpeg`: path to FFmpeg;
- `video`: codec, preset, CRF, pixel format, profile, and extra arguments;
- `audio`: codec, bitrate, channels, sample rate, and extra arguments;
- `container`: for example `movflags` and extra arguments.

The current `video_transform.json` uses `input_prefix` set to `y`, output extension `.mp4`, `libx264` video with `crf 26`, `fast` preset, `high` profile, `aac` 128k audio, and `+faststart`.

`setup2.json` is an alternative setup with a different CRF/profile and x264 parameters.

## video_thumb.py

`video_thumb.py` creates video thumbnails as a 3x3 PNG contact sheet.

The pixel font used for titles and time labels is extracted into `lib/pixel_font.py`, so it can also be reused by other tools.

An example of using the font is in `test_pixel_font.py`; it creates a 320x240 PNG preview at `new_thumb/pixel_font_demo.png`.

Typical usage:

```powershell
python video_thumb.py
```

What it does:

- finds videos in the input folder;
- selects 9 timestamps spread across the duration of each video;
- extracts frames from those timestamps through FFmpeg;
- combines them into one 3x3 PNG image;
- can draw `HH:MM:SS` time labels;
- can draw a top bar with the source file name;
- supports fast keyframe seeking, or more accurate but slower seeking through `--accurate`.

Useful options:

```powershell
python video_thumb.py --output-dir new_thumb
python video_thumb.py --size 480:270
python video_thumb.py --no-label
python video_thumb.py --no-title
python video_thumb.py --overwrite
python video_thumb.py --accurate
```

## video_thumb.json

There is no separate `video_thumb.json` yet. The current `video_thumb.py` reads default settings from `video_transform.json` and can be pointed elsewhere through `--setup`:

```powershell
python video_thumb.py --setup video_transform.json
```

For thumbnails, the practical fields used from `video_transform.json` are mainly:

- `source_dir`: where input videos are read from;
- `output_dir`: where PNG outputs are saved;
- `ffmpeg`: path to the local FFmpeg binary.

If thumbnail configuration needs to be separated from video conversion later, it makes sense to add a dedicated `video_thumb.json` and run:

```powershell
python video_thumb.py --setup video_thumb.json
```

Example future `video_thumb.json`:

```json
{
  "source_dir": "src",
  "output_dir": "new_thumb",
  "ffmpeg": "tools/ffmpeg-npm/node_modules/@ffmpeg-installer/win32-x64/ffmpeg.exe"
}
```
