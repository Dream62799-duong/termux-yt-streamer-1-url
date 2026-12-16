import html
import json
import os
import random
import signal
import subprocess
import sys
import threading
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse

# =========================================================================
# MODULE 1: CONFIG & SYSTEM CONFIGURATION
# =========================================================================
PORT = 8088
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
RUNTIME_DIR = os.path.join(BASE_DIR, "runtime")
os.makedirs(RUNTIME_DIR, exist_ok=True)

VN_TZ = timezone(timedelta(hours=7))

BG_IMAGE = os.path.join(BASE_DIR, "anh.jpg")
BG_VIDEO = os.path.join(RUNTIME_DIR, "bg_loop.mp4")
PLAYLIST_FILE = os.path.join(RUNTIME_DIR, "playlist.txt")
PID_FILE = os.path.join(RUNTIME_DIR, "stream.pid")
FFMPEG_PID_FILE = os.path.join(RUNTIME_DIR, "ffmpeg.pid")
LOG_FILE = os.path.join(RUNTIME_DIR, "stream.log")
CONFIG_FILE = os.path.join(RUNTIME_DIR, "stream_config.json")
NOW_PLAYING_FILE = os.path.join(RUNTIME_DIR, "now_playing.json")
SH_FILE = os.path.join(RUNTIME_DIR, "run_ffmpeg.sh")

SUPPORTED_AUDIO_EXTS = (".mp3", ".m4a", ".opus", ".ogg", ".webm", ".wav", ".flac")

DEFAULT_CONFIG = {
    "title": "24/7 Chill & Relax Music - No Ads",
    "rtmp_url": "rtmp://a.rtmp.youtube.com/live2",
    "stream_key": "",
    "source_url": "",
    "restart_time": "",       # HH:MM format in VN time (e.g., "04:00"), empty = disabled
    "auto_restart": False,    # Enable/disable automatic tool restart by VN time
}


def get_vn_now() -> datetime:
    """Return the current time in Vietnam timezone (UTC+7)."""
    return datetime.now(VN_TZ)


def normalize_hhmm(raw_time: str) -> str:
    """Normalize an HH:MM time string; return an empty string if invalid."""
    if not raw_time:
        return ""
    parts = raw_time.strip().split(":")
    if len(parts) != 2:
        return ""
    try:
        hour = int(parts[0])
        minute = int(parts[1])
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return f"{hour:02d}:{minute:02d}"
    except ValueError:
        pass
    return ""


def load_config() -> dict:
    """Load configuration from the JSON file."""
    cfg = DEFAULT_CONFIG.copy()
    if not os.path.exists(CONFIG_FILE):
        return cfg
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            saved = json.load(f)
        if isinstance(saved, dict):
            for key in ("title", "rtmp_url", "stream_key", "source_url"):
                if key in saved and saved[key] is not None:
                    cfg[key] = str(saved[key]).strip()
            if "restart_time" in saved and saved["restart_time"] is not None:
                cfg["restart_time"] = normalize_hhmm(str(saved["restart_time"]))
            if "auto_restart" in saved:
                cfg["auto_restart"] = bool(saved["auto_restart"])
    except Exception as exc:
        print(f"[CONFIG] Failed to load configuration: {exc}")
    return cfg


def save_config(cfg: dict) -> dict:
    """Save configuration to the JSON file."""
    cleaned = {
        "title": str(cfg.get("title", "")).strip(),
        "rtmp_url": str(cfg.get("rtmp_url", DEFAULT_CONFIG["rtmp_url"])).strip(),
        "stream_key": str(cfg.get("stream_key", "")).strip(),
        "source_url": str(cfg.get("source_url", "")).strip(),
        "restart_time": normalize_hhmm(str(cfg.get("restart_time", ""))),
        "auto_restart": bool(cfg.get("auto_restart", False)),
    }
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cleaned, f, ensure_ascii=False, indent=2)
    return cleaned


# =========================================================================
# MODULE 2: MEDIA & STREAM SOURCES
# =========================================================================
def is_http_or_stream_url(raw_source: str) -> bool:
    """Check whether the input string is a streaming or online URL."""
    parsed = urlparse(raw_source.strip())
    return parsed.scheme.lower() in {"http", "https", "rtmp", "rtmps", "rtsp", "mms", "mmsh"}


def resolve_local_path(raw_source: str) -> str:
    """Normalize a local file or folder path."""
    return os.path.abspath(os.path.expanduser(raw_source.strip().strip('"').strip("'")))


def ensure_background_video() -> tuple[bool, str]:
    """Create a 720p@15fps looping background video from anh.jpg if missing or newer."""
    if not os.path.exists(BG_IMAGE):
        return False, "❌ Error: 'anh.jpg' was not found next to this Python script!"

    need_build = (
        not os.path.exists(BG_VIDEO)
        or os.path.getmtime(BG_IMAGE) > os.path.getmtime(BG_VIDEO)
    )
    if not need_build:
        return True, ""

    cmd = [
        "ffmpeg", "-y", "-loop", "1", "-i", BG_IMAGE,
        "-c:v", "libx264", "-preset", "ultrafast", "-t", "10", "-pix_fmt", "yuv420p",
        "-vf", "scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2",
        "-r", "15", "-g", "30", BG_VIDEO,
    ]
    try:
        res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if res.returncode != 0 or not os.path.exists(BG_VIDEO):
            return False, "❌ Error: Failed to generate background video 'bg_loop.mp4' from 'anh.jpg'!"
        return True, ""
    except FileNotFoundError:
        return False, "❌ Error: FFmpeg is not installed!"


def scan_local_audio_files(folder_path: str) -> list[str]:
    """Recursively scan supported audio files inside a local folder."""
    files = []
    for root, _, filenames in os.walk(folder_path):
        for name in filenames:
            if name.lower().endswith(SUPPORTED_AUDIO_EXTS):
                files.append(os.path.abspath(os.path.join(root, name)))
    return files


def build_playlist_from_local_folder(folder_path: str) -> tuple[bool, list[str], str]:
    """Generate playlist.txt for FFmpeg concat from a local folder."""
    files = scan_local_audio_files(folder_path)
    if not files:
        return False, [], f"❌ No supported audio files found in: {folder_path}"

    random.shuffle(files)
    with open(PLAYLIST_FILE, "w", encoding="utf-8") as f:
        for m_path in files:
            safe_path = m_path.replace("'", "'\\''")
            f.write(f"file '{safe_path}'\n")
    return True, files, ""


# =========================================================================
# MODULE 3: STREAMER & NOW-PLAYING MANAGER (KEEP STREAM ON TOOL RESTART)
# =========================================================================
def append_log(message: str) -> None:
    """Append a log entry with Vietnam timestamp."""
    ts = get_vn_now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"[{ts}] {message}\n")
    except Exception:
        pass


def write_now_playing(item_name: str, source_type: str = "", active: bool = True) -> None:
    """Update the currently playing item info."""
    payload = {
        "active": active,
        "item_name": item_name.strip() if item_name else "",
        "source_type": source_type,
        "updated_at": get_vn_now().strftime("%H:%M:%S %d/%m/%Y"),
    }
    try:
        with open(NOW_PLAYING_FILE, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def get_now_playing(is_running: bool) -> dict:
    """Retrieve currently playing item details."""
    if not is_running:
        return {
            "active": False,
            "item_name": "Nothing currently playing",
            "source_type": "",
        }

    if os.path.exists(NOW_PLAYING_FILE):
        try:
            with open(NOW_PLAYING_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and data.get("item_name"):
                return {
                    "active": True,
                    "item_name": str(data["item_name"]),
                    "source_type": str(data.get("source_type", "")),
                }
        except Exception:
            pass

    return {
        "active": True,
        "item_name": "Streaming live",
        "source_type": "",
    }


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except Exception:
        return False


def is_stream_running() -> bool:
    """Check whether the stream process (wrapper or ffmpeg) is currently running."""
    wrapper_alive = False
    if os.path.exists(PID_FILE):
        try:
            with open(PID_FILE, "r", encoding="utf-8") as f:
                wpid = int(f.read().strip())
            if _pid_alive(wpid):
                wrapper_alive = True
            else:
                os.remove(PID_FILE)
        except Exception:
            pass

    ffmpeg_alive = False
    if os.path.exists(FFMPEG_PID_FILE):
        try:
            with open(FFMPEG_PID_FILE, "r", encoding="utf-8") as f:
                fpid = int(f.read().strip())
            if _pid_alive(fpid):
                ffmpeg_alive = True
            else:
                os.remove(FFMPEG_PID_FILE)
        except Exception:
            pass

    return wrapper_alive or ffmpeg_alive


def _build_ffmpeg_script(full_rtmp: str, audio_input_args: str, item_label: str) -> str:
    """Build a Bash script that keeps ffmpeg running continuously & reconnects on drop."""
    safe_label = item_label.replace('"', '\\"')
    return f"""#!/usr/bin/env bash
while true; do
  echo "[$(TZ='Asia/Ho_Chi_Minh' date '+%Y-%m-%d %H:%M:%S')] Starting playback: {safe_label}" >> "{LOG_FILE}"
  ffmpeg -re -stream_loop -1 -i "{BG_VIDEO}" \\
    {audio_input_args} \\
    -map 0:v:0 -map 1:a:0 \\
    -c:v copy -c:a aac -b:a 128k -ar 44100 -f flv "{full_rtmp}" >> "{LOG_FILE}" 2>&1 &
  FF_PID=$!
  echo "$FF_PID" > "{FFMPEG_PID_FILE}"
  wait "$FF_PID"
  echo "[$(TZ='Asia/Ho_Chi_Minh' date '+%Y-%m-%d %H:%M:%S')] Connection interrupted, retrying in 5 seconds..." >> "{LOG_FILE}"
  sleep 5
done
"""


def start_stream(cfg: dict) -> str:
    """Start streaming from a single URL or local file/folder path."""
    rtmp_server = cfg.get("rtmp_url", "").strip().rstrip("/")
    stream_key = cfg.get("stream_key", "").strip().lstrip("/")
    raw_source = cfg.get("source_url", "").strip()
    title_note = cfg.get("title", "").strip()

    if not rtmp_server or not stream_key:
        return "❌ Error: Please enter both the RTMP Server URL and Stream Key!"
    if not raw_source:
        return "❌ Error: Please enter a URL or audio file/folder path in step 4!"
    if is_stream_running():
        return "⚠️ The stream is already running! Click STOP STREAM before starting again."

    ok_bg, bg_err = ensure_background_video()
    if not ok_bg:
        return bg_err

    full_rtmp = f"{rtmp_server}/{stream_key}"

    if is_http_or_stream_url(raw_source):
        audio_args = f'-i "{raw_source}"'
        item_name = title_note if title_note else raw_source
        source_type = "Online URL"
        summary_msg = f"✅ Started streaming from URL: {raw_source}"
    else:
        resolved = resolve_local_path(raw_source)
        if not os.path.exists(resolved):
            return f"❌ Error: Path or URL not found: {raw_source}"

        if os.path.isdir(resolved):
            ok_pl, files, pl_err = build_playlist_from_local_folder(resolved)
            if not ok_pl:
                return pl_err
            audio_args = f'-f concat -safe 0 -stream_loop -1 -i "{PLAYLIST_FILE}"'
            item_name = title_note or f"{os.path.basename(resolved) or resolved} ({len(files)} tracks)"
            source_type = f"Folder ({len(files)} tracks)"
            summary_msg = f"✅ Started streaming from folder ({len(files)} audio tracks)!"
        else:
            audio_args = f'-stream_loop -1 -i "{resolved}"'
            item_name = title_note or os.path.basename(resolved)
            source_type = "Single File"
            summary_msg = f"✅ Started streaming from file: {os.path.basename(resolved)}"

    sh_content = _build_ffmpeg_script(full_rtmp, audio_args, item_name)
    with open(SH_FILE, "w", encoding="utf-8") as f:
        f.write(sh_content)
    os.chmod(SH_FILE, 0o755)

    proc = subprocess.Popen(
        ["bash", SH_FILE],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    with open(PID_FILE, "w", encoding="utf-8") as f:
        f.write(str(proc.pid))

    write_now_playing(item_name=item_name, source_type=source_type, active=True)
    append_log(f"Started stream: {item_name}")
    return summary_msg


def stop_stream() -> str:
    """Completely stop the stream and ffmpeg processes (only when user clicks STOP)."""
    stopped = False

    if os.path.exists(FFMPEG_PID_FILE):
        try:
            with open(FFMPEG_PID_FILE, "r", encoding="utf-8") as f:
                fpid = int(f.read().strip())
            if _pid_alive(fpid):
                os.kill(fpid, signal.SIGKILL)
                stopped = True
        except Exception:
            pass
        if os.path.exists(FFMPEG_PID_FILE):
            os.remove(FFMPEG_PID_FILE)

    if os.path.exists(PID_FILE):
        try:
            with open(PID_FILE, "r", encoding="utf-8") as f:
                wpid = int(f.read().strip())
            os.killpg(os.getpgid(wpid), signal.SIGKILL)
            stopped = True
        except Exception as exc:
            print(f"[STREAMER] Failed to stop process: {exc}")
        if os.path.exists(PID_FILE):
            os.remove(PID_FILE)

    subprocess.run(["pkill", "-f", "ffmpeg"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    write_now_playing(item_name="Nothing currently playing", source_type="", active=False)

    if stopped:
        append_log("Stopped live stream.")
        return "🛑 Live stream stopped!"
    return "ℹ️ Stream is currently off."


def restart_tool_keep_stream(reason: str = "Manual") -> str:
    """
    Restart the controller/tool while STRICTLY KEEPING the ffmpeg stream pushing
    to YouTube (to prevent YouTube from ending the stream after 30s without signal).
    """
    cfg = load_config()
    ensure_background_video()

    raw_source = cfg.get("source_url", "").strip()
    title_note = cfg.get("title", "").strip()

    if is_stream_running():
        # Refresh playlist/now-playing info without killing the ffmpeg process
        if raw_source and not is_http_or_stream_url(raw_source):
            resolved = resolve_local_path(raw_source)
            if os.path.isdir(resolved):
                ok_pl, files, _ = build_playlist_from_local_folder(resolved)
                if ok_pl:
                    item_name = title_note or f"{os.path.basename(resolved) or resolved} ({len(files)} tracks)"
                    write_now_playing(item_name=item_name, source_type=f"Folder ({len(files)} tracks)", active=True)
            elif os.path.exists(resolved):
                item_name = title_note or os.path.basename(resolved)
                write_now_playing(item_name=item_name, source_type="Single File", active=True)
        elif raw_source:
            item_name = title_note if title_note else raw_source
            write_now_playing(item_name=item_name, source_type="Online URL", active=True)

        append_log(f"Restarted tool ({reason}) - KEPT YouTube stream running.")
        return f"🔄 Restarted tool ({reason}) and kept the YouTube stream running (no interruption)."

    # If the stream is off, just refresh status & config
    write_now_playing(item_name="Nothing currently playing", source_type="", active=False)
    append_log(f"Restarted tool ({reason}) - stream is currently off.")
    return f"🔄 Restarted tool ({reason})!"


def get_logs(lines: int = 18) -> str:
    """Read the most recent log lines."""
    if not os.path.exists(LOG_FILE):
        return "No activity logs yet."
    try:
        with open(LOG_FILE, "r", encoding="utf-8", errors="ignore") as f:
            return "".join(f.readlines()[-lines:])
    except Exception:
        return "Unable to read log file."


# =========================================================================
# MODULE 4: AUTO-RESTART SCHEDULER (TOOL RESTART ONLY, KEEP STREAM)
# =========================================================================
def start_tool_restart_watcher() -> None:
    """Monitor VN time to restart the tool without interrupting the ffmpeg process."""
    def _watcher():
        last_triggered_key = None
        while True:
            try:
                time.sleep(15)
                cfg = load_config()
                if not cfg.get("auto_restart"):
                    continue
                target_hhmm = normalize_hhmm(cfg.get("restart_time", ""))
                if not target_hhmm:
                    continue

                now_vn = get_vn_now()
                current_hhmm = now_vn.strftime("%H:%M")
                if current_hhmm == target_hhmm:
                    trigger_key = f"{now_vn.strftime('%Y-%m-%d')}#{target_hhmm}"
                    if trigger_key != last_triggered_key:
                        last_triggered_key = trigger_key
                        msg = restart_tool_keep_stream(reason=f"VN Schedule {target_hhmm}")
                        print(f"[AUTO-RESTART] {msg}")
            except Exception as exc:
                print(f"[AUTO-RESTART] Error: {exc}")

    t = threading.Thread(target=_watcher, daemon=True)
    t.start()


# =========================================================================
# MODULE 5: WEB UI & HTTP SERVER
# =========================================================================
class StreamRequestHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def _extract_form_config(self, params: dict) -> dict:
        return {
            "title": params.get("title", [""])[0],
            "rtmp_url": params.get("rtmp_url", [""])[0],
            "stream_key": params.get("stream_key", [""])[0],
            "source_url": params.get("source_url", [""])[0],
            "restart_time": params.get("restart_time", [""])[0],
            "auto_restart": "auto_restart" in params,
        }

    def render_page(self, message: str = "") -> None:
        cfg = load_config()
        running = is_stream_running()
        now_playing = get_now_playing(running)
        vn_now = get_vn_now()

        vn_time_str = vn_now.strftime("%H:%M:%S")
        vn_date_str = vn_now.strftime("%d/%m/%Y")

        status_class = "online" if running else "offline"
        status_text = "🟢 LIVE STREAMING" if running else "⚪ OFFLINE"

        playing_class = "playing-active" if running else "playing-idle"
        playing_badge = f" ({html.escape(now_playing['source_type'])})" if now_playing.get("source_type") and running else ""
        playing_text = f"{html.escape(now_playing['item_name'])}{playing_badge}"

        msg_html = f'<div class="msg">{html.escape(message)}</div>' if message else ""
        logs = html.escape(get_logs(18))
        auto_restart_checked = "checked" if cfg.get("auto_restart") else ""

        action_btn_html = (
            '<button type="submit" name="action" value="stop" class="btn btn-main btn-stop">⏹ STOP STREAM</button>'
            if running
            else '<button type="submit" name="action" value="start" class="btn btn-main btn-start">▶ START STREAM</button>'
        )

        page = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>YouTube Live Station</title>
    <style>
        body {{ font-family: sans-serif; background: #121212; color: #e0e0e0; padding: 15px; max-width: 720px; margin: auto; }}
        .card {{ background: #1e1e1e; padding: 20px; border-radius: 10px; box-shadow: 0 4px 10px rgba(0,0,0,0.5); margin-bottom: 15px; }}
        .header-row {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; flex-wrap: wrap; }}
        h2 {{ margin: 0; color: #ff4444; }}
        .vn-clock-box {{ background: #252525; border: 1px solid #3a3a3a; border-radius: 8px; padding: 8px 12px; text-align: right; min-width: 165px; }}
        .vn-clock-title {{ font-size: 11px; color: #aaa; text-transform: uppercase; letter-spacing: 0.4px; }}
        .vn-clock-time {{ font-size: 20px; font-weight: bold; color: #74c69d; font-variant-numeric: tabular-nums; margin-top: 2px; }}
        .vn-clock-date {{ font-size: 12px; color: #bbb; }}
        .status {{ padding: 10px; border-radius: 6px; margin: 12px 0 10px; font-weight: bold; text-align: center; }}
        .online {{ background: #1b4332; color: #74c69d; }}
        .offline {{ background: #3d1c1c; color: #ff8fa3; }}
        .now-playing-box {{ padding: 10px 12px; border-radius: 6px; margin-bottom: 14px; border: 1px solid #333; background: #181818; }}
        .now-playing-label {{ font-size: 11px; color: #aaa; text-transform: uppercase; letter-spacing: 0.4px; margin-bottom: 4px; }}
        .now-playing-value {{ font-size: 14px; font-weight: bold; word-break: break-word; }}
        .playing-active .now-playing-value {{ color: #ffd166; }}
        .playing-idle .now-playing-value {{ color: #9e9e9e; }}
        label {{ display: block; margin: 12px 0 5px; font-weight: bold; font-size: 14px; }}
        input[type="text"], input[type="password"], input[type="time"] {{ width: 100%; padding: 10px; border-radius: 6px; border: 1px solid #333; background: #2c2c2c; color: #fff; box-sizing: border-box; }}
        .restart-box {{ background: #181818; border: 1px solid #2e2e2e; border-radius: 8px; padding: 12px; margin-top: 6px; }}
        .restart-row {{ display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }}
        .restart-time-wrap {{ width: 150px; }}
        .check-row {{ display: flex; align-items: center; gap: 8px; margin-top: 10px; font-size: 13px; color: #ddd; }}
        .check-row input[type="checkbox"] {{ width: 16px; height: 16px; accent-color: #cc0000; }}
        .hint {{ font-size: 12px; color: #999; margin-top: 6px; line-height: 1.45; }}
        .btn-group {{ display: flex; gap: 10px; margin-top: 16px; flex-wrap: wrap; }}
        .btn {{ display: inline-block; padding: 12px; border: none; border-radius: 6px; font-size: 15px; font-weight: bold; cursor: pointer; }}
        .btn-main {{ flex: 1; min-width: 180px; }}
        .btn-save {{ background: #2b4c7e; color: #fff; padding: 12px 16px; }}
        .btn-restart {{ background: #6c4f17; color: #ffd166; padding: 12px 14px; }}
        .btn-start {{ background: #cc0000; color: #fff; }}
        .btn-stop {{ background: #444; color: #fff; }}
        .msg {{ background: #2b2d42; color: #a8dadc; padding: 10px; border-radius: 6px; margin-bottom: 15px; }}
        pre {{ background: #000; color: #0f0; padding: 10px; border-radius: 6px; overflow-x: auto; font-size: 12px; max-height: 240px; white-space: pre-wrap; }}
    </style>
</head>
<body>
<div class="card">
    <div class="header-row">
        <h2>📱 YouTube Live Station</h2>
        <div class="vn-clock-box">
            <div class="vn-clock-title">🇻🇳 Vietnam Time (UTC+7)</div>
            <div id="vn-clock" class="vn-clock-time">{vn_time_str}</div>
            <div id="vn-date" class="vn-clock-date">{vn_date_str}</div>
        </div>
    </div>

    <div class="status {status_class}">Status: {status_text}</div>

    <div class="now-playing-box {playing_class}">
        <div class="now-playing-label">🎵 Now Playing</div>
        <div class="now-playing-value">{playing_text}</div>
    </div>

    {msg_html}

    <form method="POST">
        <label>1. Stream Note / Title:</label>
        <input type="text" name="title" value="{html.escape(cfg['title'])}" placeholder="e.g., 24/7 Lofi Chill Music...">

        <label>2. Stream Server URL:</label>
        <input type="text" name="rtmp_url" value="{html.escape(cfg['rtmp_url'])}" placeholder="rtmp://a.rtmp.youtube.com/live2" required>

        <label>3. Stream Key:</label>
        <input type="password" name="stream_key" value="{html.escape(cfg['stream_key'])}" placeholder="Paste Stream Key from YouTube Studio" required>

        <label>4. Source URL / Path:</label>
        <input type="text" name="source_url" value="{html.escape(cfg['source_url'])}" placeholder="e.g., https://.../stream.m3u8 or /sdcard/Music/chill_music">
        <div class="hint">
            Enter <b>1 online URL</b> or <b>1 local audio folder/file path</b> on the device.
        </div>

        <label>5. Tool Restart Time (VN Time):</label>
        <div class="restart-box">
            <div class="restart-row">
                <div class="restart-time-wrap">
                    <input type="time" name="restart_time" value="{html.escape(cfg['restart_time'])}">
                </div>
                <button type="submit" name="action" value="restart_tool" class="btn btn-restart">🔄 Restart Tool Now</button>
            </div>
            <label class="check-row">
                <input type="checkbox" name="auto_restart" value="1" {auto_restart_checked}>
                <span>Automatically restart tool at scheduled VN time (keep YouTube stream running)</span>
            </label>
            <div class="hint">
                When restarting the tool, the controller/config refreshes without <b>stopping the FFmpeg process</b> so YouTube won't end the stream after 30 seconds.
            </div>
        </div>

        <div class="btn-group">
            <button type="submit" name="action" value="save" class="btn btn-save">💾 Save Settings</button>
            {action_btn_html}
        </div>
    </form>
</div>

<div class="card">
    <strong>📜 FFmpeg Log:</strong>
    <pre>{logs}</pre>
</div>

<script>
(function() {{
    const clockEl = document.getElementById("vn-clock");
    const dateEl = document.getElementById("vn-date");
    function updateVnClock() {{
        const now = new Date();
        const timeStr = new Intl.DateTimeFormat("en-GB", {{
            timeZone: "Asia/Ho_Chi_Minh",
            hour: "2-digit",
            minute: "2-digit",
            second: "2-digit",
            hour12: false
        }}).format(now);
        const dateStr = new Intl.DateTimeFormat("en-GB", {{
            timeZone: "Asia/Ho_Chi_Minh",
            day: "2-digit",
            month: "2-digit",
            year: "numeric"
        }}).format(now);
        if (clockEl) clockEl.textContent = timeStr;
        if (dateEl) dateEl.textContent = dateStr;
    }}
    updateVnClock();
    setInterval(updateVnClock, 1000);
}})();
</script>
</body>
</html>"""

        self.send_response(200)
        self.send_header("Content-type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(page.encode("utf-8"))

    def do_GET(self):
        self.render_page()

    def do_POST(self):
        content_length = int(self.headers.get("Content-Length", 0))
        post_data = self.rfile.read(content_length).decode("utf-8")
        params = urllib.parse.parse_qs(post_data)
        action = params.get("action", [""])[0]

        if action == "save":
            cfg = self._extract_form_config(params)
            save_config(cfg)
            self.render_page("💾 Configuration saved!")
        elif action == "start":
            cfg = self._extract_form_config(params)
            save_config(cfg)
            msg = start_stream(cfg)
            self.render_page(msg)
        elif action == "stop":
            msg = stop_stream()
            self.render_page(msg)
        elif action == "restart_tool":
            cfg = self._extract_form_config(params)
            save_config(cfg)
            msg = restart_tool_keep_stream(reason="Manual via Web")
            self.render_page(msg)
        else:
            self.render_page()


# =========================================================================
# MODULE 6: APPLICATION ENTRYPOINT
# =========================================================================
def main() -> None:
    start_tool_restart_watcher()
    print(f"🚀 Control Web UI running at: http://127.0.0.1:{PORT}")
    server = HTTPServer(("0.0.0.0", PORT), StreamRequestHandler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[APP] Web Server stopped (active stream, if running, remains intact).")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
