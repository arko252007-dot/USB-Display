# Changelog

All notable changes to this project will be documented in this file.

## [v1.0.0] - 2026-12-27

### Added
- Native GNOME Wayland virtual extended monitor via `org.gnome.Mutter.ScreenCast` (`RecordVirtual` keepalive + `RecordMonitor` with embedded mouse cursor).
- USB-only `127.0.0.1` HTTP/WebSocket streaming over `adb reverse` (zero Wi-Fi exposure, zero Android APK required).
- Hardware H.264 encoding (VA-API across primary/secondary render nodes, NVIDIA NVENC) with automatic `x264enc` / `openh264enc` software fallback.
- WebCodecs (`VideoDecoder` + `AudioDecoder`) and WebGL `<canvas>` plain-HTML viewer with automatic Chrome Custom Tab launch, auto-fullscreen, Wake Lock, and automatic reconnects.
- Playback-only desktop audio toggle (`[A]` / `--audio`) via a temporary PipeWire virtual sink (`Stream/Input/Audio/Internal`) without accessing microphones or triggering GNOME's mic indicator.
- Full-screen adaptive CLI/TUI dashboard (`USB-Display`), multi-device ADB `--serial` support, environment preflight checks, `install.sh`, and automated GitHub Releases workflow.
