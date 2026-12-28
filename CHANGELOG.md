# Changelog

All notable changes to this project will be documented in this file.

## [v1.0.1] - 2026-12-28

> **Note for `v1.0.0` users:** Please update to `v1.0.1` for important localhost/ADB authentication hardening and cold-boot USB fixes (`git pull` if cloned from Git, or extract the `v1.0.1` release archive and run `./install.sh --no-apt`).

### Security
- Require either a valid `usb_display_session` cookie or a single-use launch token on `GET /`, redirecting (`302` to `/`) so tokens are stripped and never logged.
- Display a one-time tokenized URL under `--no-open` and a `"Session expired — reopen from the PC"` message/overlay for stale tabs after server restarts.
- Validate the HTTP `Host` header against `localhost`/`127.0.0.1` on `/` and `/ws`, and restrict CSP `connect-src` to `'self'` and loopback WebSockets on the active port.
- Guard `"need_fullscreen"` ADB taps so taps are only sent when Chrome `CustomTabActivity` is the focused Android window.

### Fixed
- Handle cold-boot `adb start-server` / `offline` USB handshakes on startup and automatically recover dropped `adb reverse` tunnels in the background.
- Suppress harmless `libgstvulkan.so` `GstIntRange` critical warnings on cold GStreamer registry scans (`VK_DRIVER_FILES=/dev/null`, `VK_ICD_FILENAMES=/dev/null`).
- Preserve existing Android `stay_on_while_plugged_in` flags via bitwise OR (`previous | 3`) and restore the original value on exit.

## [v1.0.0] - 2026-12-27

### Added
- Native GNOME Wayland virtual extended monitor via `org.gnome.Mutter.ScreenCast` (`RecordVirtual` keepalive + `RecordMonitor` with embedded mouse cursor).
- USB-only `127.0.0.1` HTTP/WebSocket streaming over `adb reverse` (zero Wi-Fi exposure, zero Android APK required).
- Hardware H.264 encoding (VA-API across primary/secondary render nodes, NVIDIA NVENC) with automatic `x264enc` / `openh264enc` software fallback.
- WebCodecs (`VideoDecoder` + `AudioDecoder`) and WebGL `<canvas>` plain-HTML viewer with automatic Chrome Custom Tab launch, auto-fullscreen, Wake Lock, and automatic reconnects.
- Playback-only desktop audio toggle (`[A]` / `--audio`) via a temporary PipeWire virtual sink (`Stream/Input/Audio/Internal`) without accessing microphones or triggering GNOME's mic indicator.
- Full-screen adaptive CLI/TUI dashboard (`USB-Display`), multi-device ADB `--serial` support, environment preflight checks, `install.sh`, and automated GitHub Releases workflow.
