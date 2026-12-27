#!/usr/bin/env bash
# Use the hosted image when ready; provision only missing media dependencies.
set -euo pipefail

media_ready() {
    command -v ffmpeg >/dev/null &&
    command -v ffprobe >/dev/null &&
    ffmpeg -hide_banner -h filter=subtitles 2>/dev/null | grep -F 'Render text subtitles' >/dev/null &&
    fc-list : family | grep -F 'DejaVu Sans' >/dev/null
}

if ! media_ready; then
    echo 'Media tools unavailable; installing required packages.'
    sudo apt-get -o Acquire::Retries=2 -o Acquire::http::Timeout=20 update -qq
    sudo apt-get -o Acquire::Retries=2 -o Acquire::http::Timeout=20 install -y --no-install-recommends ffmpeg fontconfig fonts-dejavu-core
fi
if ! media_ready; then
    echo '::error::FFmpeg, ffprobe, subtitle rendering, or DejaVu Sans is unavailable after setup.'
    exit 1
fi
ffprobe -version | sed -n '1p'
