# DropVid — Turbo Video Downloader

Single-file Flask app · 16× parallel fragment downloads · 360p → 8K · Batch queue

## ⚡ Quick Start

```bash
pip install -r requirements.txt
sudo apt install ffmpeg -y      # Ubuntu  |  brew install ffmpeg  # macOS
python app.py
```

Open → http://localhost:5000

## Speed Tiers

| Mode   | Threads | Use case                    |
|--------|---------|-----------------------------|
| Turbo  | 16×     | Fast internet, large files  |
| Fast   | 8×      | Balanced                    |
| Normal | 4×      | Slow/metered connections    |

## Quality Range

360p · 480p · 720p HD · 1080p Full HD · 1440p 2K · 2160p 4K · 4320p 8K

(Only qualities available on the video are selectable; others shown as N/A)

## Optional: aria2c for even faster downloads

Install aria2c and uncomment the 4 lines in `_frag_opts()`:
```bash
sudo apt install aria2 -y   # Ubuntu
brew install aria2           # macOS
```
This gives you 16 connections × 16 splits = up to 256 concurrent streams.

## Production

```bash
pip install gunicorn
gunicorn -w 4 --threads 8 -b 0.0.0.0:5000 app:app
```

## Features

- 🚀 16× concurrent fragment downloads (configurable)
- 📺 Full quality grid: 360p → 8K (N/A shown for unavailable)
- 🎵 MP3 @ 320kbps extraction
- 📦 WebM support
- 📋 Batch download queue
- 📊 Live progress: %, speed, ETA, fragment visualizer
- 🔒 Per-job temp dirs, auto-deleted 30s after download
- 🧵 Threaded Flask server (no blocking)
