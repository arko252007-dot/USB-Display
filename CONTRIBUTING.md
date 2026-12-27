# Contributing to USB-Display

Contributions, forks, and adaptations (such as KDE/wlroots backends, wireless WebRTC variants, or touch-input builds) are welcome under the [MIT License](LICENSE).

## Project Architecture

| File | Role |
| --- | --- |
| `USB-Display` | Launcher invoking `.venv/bin/python virtual_display.py "$@"` |
| `virtual_display.py` | GNOME `ScreenCast` (`RecordVirtual` + `RecordMonitor`), PipeWire/GStreamer video & audio pipelines, ADB automation, `127.0.0.1` HTTP/WebSocket server |
| `tui.py` | Full-screen ANSI alternate-buffer terminal dashboard (`DisplayState`, `TerminalUI`) |
| `index.html` | Self-contained WebCodecs (`VideoDecoder`, `AudioDecoder`) + WebGL `<canvas>` client |
| `install.sh` | Ubuntu/Debian dependency + `.venv` installer |

## Wire Protocol (Extension Point for Forks)

If you want to build a different desktop backend (e.g., KDE KWin, wlroots/Sway, X11) or a different client (e.g., desktop/iOS viewer), keep the WebSocket `/ws` framing compatible:

- **Binary frames** start with a 9-byte little-endian `<BQ` header (`uint8 type`, `uint64 pts_us`), followed by payload bytes:
  - `0` — H.264 Annex-B delta frame (`alignment=au`, `stream-format=byte-stream`)
  - `1` — H.264 Annex-B IDR keyframe (`config-interval=-1` with SPS/PPS)
  - `2` — Opus packet (48 kHz, stereo, 20 ms frames)
- **Text control messages:**
  - Server → Client: `audio:on`, `audio:off`, `shutdown`
  - Client → Server: `keyframe`, `need_fullscreen`

## Development Setup

```bash
git clone https://github.com/arko252007-dot/USB-Display.git
cd USB-Display
./install.sh
```

Run checks locally before opening a pull request:

```bash
.venv/bin/python -m py_compile virtual_display.py tui.py
bash -n USB-Display install.sh
.venv/bin/python virtual_display.py --help
```

## Guidelines

- Keep `USB-Display` bound strictly to `127.0.0.1` unless explicitly implementing an authenticated LAN mode.
- Keep desktop audio capture strictly on playback monitors (`Stream/Input/Audio/Internal`) with no microphone access.
- Test any pipeline changes with both hardware encoding and `--encoder x264`.
- Keep changes focused and document new CLI flags in `README.md`.
