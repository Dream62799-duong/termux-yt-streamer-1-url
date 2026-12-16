YouTube Live Station (24/7 FFmpeg Streamer)

A lightweight, web-controlled 24/7 live streaming utility written in Python and powered by FFmpeg. Designed for low-resource environments (such as Android Termux or Linux servers), it streams local audio folders, single audio tracks, or online stream URLs over a static looping background image—complete with automatic reconnects and zero-downtime tool restarts.

Features

• Web Control Dashboard: Manage stream keys, audio sources, schedules, and live logs cleanly from any browser on port 8088 using Python's built-in HTTP server (no external web frameworks required).
• Multi-Source Audio Support: Stream from an online URL (http, https, rtmp, rtsp, mms), a single local audio file, or recursively shuffle an entire local music folder via FFmpeg concat.
• Low-CPU Static Background Loop: Automatically converts anh.jpg into a cached 720p@15fps H.264 loop (bg_loop.mp4) and uses video stream copying (-c:v copy) during live broadcasts to minimize CPU and RAM overhead.
• Auto-Reconnect Watchdog: Wraps FFmpeg inside a persistent Bash loop (run_ffmpeg.sh) that detects dropped connections and automatically retries every 5 seconds.
• Zero-Downtime Tool Restart (VN Timezone UTC+7): Refresh playlists and reload configurations manually or on a daily Vietnam time schedule without killing the active FFmpeg process—preventing YouTube from terminating the stream due to a 30-second signal drop.
• Persistent State & Logs: Saves settings (stream_config.json), active track metadata (now_playing.json), process IDs, and timestamped FFmpeg logs inside an isolated runtime/ directory.

Supported Media & Protocols


Type	Supported Formats / Schemes
Local Audio
	.mp3, .m4a, .opus, .ogg, .webm, .wav, .flac
Online Streams
	http://, https://, rtmp://, rtmps://, rtsp://, mms://, mmsh://
Background Image
	anh.jpg (placed in the same directory as the script)


Prerequisites

• Python 3.x (uses standard library modules only — no pip packages required).
• FFmpeg installed and available in your system PATH.
	• Verify installation: Run ffmpeg -version in your terminal.
• Bash & pkill (standard on Linux and Android Termux).
• A background image named anh.jpg placed next to tool_0XYAs-.py.

Usage

1. Prepare your directory:
Ensure anh.jpg is in the same folder as the Python script.
2. Launch the control server:bash
python tool_0XYAs-.py

3. Open the Web UI:
Navigate to http://127.0.0.1:8088 (or http://<device-ip>:8088 on your local network).
4. Configure and Start:
	• Enter your Stream Server URL (defaults to rtmp://youtube.com) and Stream Key.
	• Provide either an online stream URL or a local file/folder path (e.g., /sdcard/Music/chill_music).
	• (Optional) Set a daily Tool Restart Time in Vietnam Time (UTC+7) to refresh local folder playlists without interrupting the broadcast.
	• Click ▶ START STREAM to begin broadcasting.