#!/usr/bin/env python3
"""Virtual extended monitor for Ubuntu GNOME/Wayland streamed over USB (adb reverse) + WebSocket."""

import argparse
import asyncio
import hmac
import json
import os
import pathlib
import re
import secrets
import shutil
import signal
import struct
import subprocess
import sys
import threading
import time

from aiohttp import WSMsgType, web
import gi

from tui import DisplayState, TerminalUI

gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
gi.require_version("Gst", "1.0")
from gi.repository import Gio, GLib, Gst

try:
    gi.require_version("GLibUnix", "2.0")
    from gi.repository import GLibUnix
except (ValueError, ImportError):
    GLibUnix = None

SCREENCAST_BUS_NAME = "org.gnome.Mutter.ScreenCast"
SCREENCAST_OBJ_PATH = "/org/gnome/Mutter/ScreenCast"
SCREENCAST_IFACE = "org.gnome.Mutter.ScreenCast"
SESSION_IFACE = "org.gnome.Mutter.ScreenCast.Session"
STREAM_IFACE = "org.gnome.Mutter.ScreenCast.Stream"
DISPLAY_CONFIG_BUS = "org.gnome.Mutter.DisplayConfig"
DISPLAY_CONFIG_PATH = "/org/gnome/Mutter/DisplayConfig"
DISPLAY_CONFIG_IFACE = "org.gnome.Mutter.DisplayConfig"

CURSOR_MODE_EMBEDDED = 1
APP_DIR = pathlib.Path(__file__).resolve().parent
PKT_VIDEO_DELTA = 0
PKT_VIDEO_KEY = 1
PKT_AUDIO_OPUS = 2
FRAME_HEADER = struct.Struct("<BQ")
VIRTUAL_SINK_NAME = "usb-display-audio"
WS_COOKIE_NAME = "usb_display_session"


def parse_resolution(value: str) -> tuple[int, int] | None:
    """Parse a WxH resolution string such as '1920x1080', or 'auto'."""
    if value.lower() == "auto":
        return None
    parts = value.lower().split("x")
    if len(parts) != 2:
        raise argparse.ArgumentTypeError(
            f"Invalid resolution '{value}'. Expected WxH (e.g. 1920x1080) or 'auto'."
        )
    try:
        width, height = int(parts[0]), int(parts[1])
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"Invalid resolution '{value}'. Width and height must be integers."
        ) from exc
    if width < 16 or height < 16 or width > 7680 or height > 4320:
        raise argparse.ArgumentTypeError(
            "Resolution width must be 16..7680 and height must be 16..4320."
        )
    return width, height


def _run_adb(
    args: list[str], timeout: float = 4.0, serial: str | None = None
) -> subprocess.CompletedProcess[str]:
    """Run an adb command detached from stdin so it never steals TUI input."""
    cmd = ["adb"]
    if serial:
        cmd.extend(["-s", serial])
    cmd.extend(args)
    return subprocess.run(
        cmd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _parse_adb_devices(output: str) -> tuple[list[str], list[str], list[str]]:
    """Parse 'adb devices' output into authorized, unauthorized, and transient/offline lists."""
    authorized: list[str] = []
    unauthorized: list[str] = []
    offline: list[str] = []
    for line in output.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 2:
            continue
        ser, state = parts[0], parts[1]
        if state == "device":
            authorized.append(ser)
        elif state in ("offline", "authorizing", "connecting"):
            offline.append(ser)
        elif state == "unauthorized":
            unauthorized.append(ser)
    return authorized, unauthorized, offline


def resolve_adb_device(
    requested_serial: str | None = None, wait_seconds: float = 6.0
) -> tuple[str | None, str | None]:
    """Resolve an authorized ADB device serial, waiting briefly through cold daemon/USB handshakes."""
    if shutil.which("adb") is None:
        return None, "adb not installed (run: sudo apt install adb)"

    try:
        srv_res = _run_adb(["start-server"], timeout=6)
    except Exception as exc:
        return None, f"adb start-server failed: {exc}"

    if srv_res.returncode != 0:
        err = srv_res.stderr.strip() or srv_res.stdout.strip() or "adb start-server failed"
        if requested_serial:
            raise RuntimeError(err)
        return None, err

    start_time = time.monotonic()
    deadline = start_time + max(0.0, wait_seconds)
    empty_deadline = start_time + min(1.0, max(0.0, wait_seconds))
    last_err: str | None = None
    unauthorized: list[str] = []
    offline: list[str] = []

    while True:
        try:
            res = _run_adb(["devices"], timeout=4)
        except Exception as exc:
            last_err = f"adb check failed: {exc}"
            res = None

        if res is not None and res.returncode != 0:
            last_err = res.stderr.strip() or res.stdout.strip() or "adb devices failed"
            res = None

        if res is not None:
            authorized, unauthorized, offline = _parse_adb_devices(res.stdout)
            if requested_serial:
                if requested_serial in authorized:
                    return requested_serial, None
            elif authorized:
                note = None
                if len(authorized) > 1:
                    note = f"Multiple ADB devices found; using {authorized[0]} (pass --serial to select another)"
                return authorized[0], note

            has_transient = bool(offline) if not requested_serial else (requested_serial in offline)
            now = time.monotonic()
            if has_transient and now < deadline:
                time.sleep(0.4)
                continue
            if not (authorized or unauthorized or offline) and now < empty_deadline:
                time.sleep(0.35)
                continue
        elif time.monotonic() < empty_deadline:
            time.sleep(0.35)
            continue

        break

    if requested_serial:
        if requested_serial in unauthorized:
            raise RuntimeError(
                f"ADB device '{requested_serial}' is unauthorized — tap 'Allow USB debugging' on the device."
            )
        if requested_serial in offline:
            raise RuntimeError(
                f"ADB device '{requested_serial}' is offline — reconnect the USB cable."
            )
        raise RuntimeError(f"ADB device '{requested_serial}' not found.")

    if last_err:
        return None, last_err
    if unauthorized:
        return None, f"ADB device {unauthorized[0]} unauthorized — tap 'Allow USB debugging' on device"
    if offline:
        return None, f"ADB device {offline[0]} offline — reconnect USB cable"
    return None, "No ADB device detected (using fallback resolution if --resolution auto)"


def detect_adb_device(
    serial: str | None = None,
) -> tuple[str | None, tuple[int, int] | None, tuple[int, int]]:
    """Query connected ADB device name, landscape resolution (WxH), and safe tap point."""
    name: str | None = None
    size: tuple[int, int] | None = None
    tap_xy = (400, 400)
    if not serial:
        return None, None, tap_xy
    try:
        mfg = _run_adb(["shell", "getprop", "ro.product.manufacturer"], timeout=3, serial=serial)
        mdl = _run_adb(["shell", "getprop", "ro.product.model"], timeout=3, serial=serial)
        if mfg.returncode == 0 or mdl.returncode == 0:
            parts = [
                p.strip()
                for p in (mfg.stdout.strip().capitalize(), mdl.stdout.strip())
                if p.strip()
            ]
            if parts:
                cleaned = re.sub(r"[^A-Za-z0-9 ._+-]", "", " ".join(parts)).strip()
                if cleaned:
                    name = cleaned[:64]

        res = _run_adb(["shell", "wm", "size"], timeout=3, serial=serial)
        if res.returncode == 0:
            for line in res.stdout.splitlines():
                if "Physical size:" in line:
                    size_part = line.split(":", 1)[1].strip()
                    w_str, h_str = size_part.lower().split("x")
                    w, h = int(w_str), int(h_str)
                    size = (max(w, h), min(w, h))
                    mid = max(100, min(w, h) // 2)
                    tap_xy = (mid, mid)
                    break
    except Exception:
        return None, None, tap_xy
    return name, size, tap_xy


def preflight_check(bus: Gio.DBusConnection) -> None:
    """Verify GNOME Wayland ScreenCast and core GStreamer plugins are available."""
    session_type = os.environ.get("XDG_SESSION_TYPE", "").lower()
    if session_type and session_type != "wayland":
        raise RuntimeError(
            f"Unsupported session type '{session_type}'. USB-Display requires GNOME on Wayland "
            "(org.gnome.Mutter.ScreenCast)."
        )

    try:
        bus.call_sync(
            SCREENCAST_BUS_NAME,
            SCREENCAST_OBJ_PATH,
            "org.freedesktop.DBus.Peer",
            "Ping",
            None,
            None,
            Gio.DBusCallFlags.NONE,
            2000,
            None,
        )
    except GLib.Error as exc:
        raise RuntimeError(
            "GNOME Mutter ScreenCast D-Bus service is unavailable "
            f"({exc.message}). Make sure you are running inside a GNOME Wayland session."
        ) from exc

    missing = [
        elem
        for elem in ("pipewiresrc", "h264parse", "appsink", "videoconvert")
        if not Gst.ElementFactory.find(elem)
    ]
    if missing:
        raise RuntimeError(
            f"Missing required GStreamer element(s): {', '.join(missing)}. "
            "Install with: sudo apt install gstreamer1.0-pipewire gstreamer1.0-plugins-bad gstreamer1.0-plugins-base"
        )


def _format_elem_props(factory_name: str, props: dict[str, object]) -> str:
    """Build element description setting only properties supported by the installed plugin."""
    elem = Gst.ElementFactory.make(factory_name, None)
    if elem is None:
        return factory_name
    parts = [factory_name]
    for key, val in props.items():
        if elem.find_property(key) is not None:
            if isinstance(val, bool):
                parts.append(f"{key}={'true' if val else 'false'}")
            else:
                parts.append(f"{key}={val}")
    return " ".join(parts)


def select_encoder_chain(preference: str = "auto", bitrate: int = 4000) -> tuple[str, str]:
    """Select the best available H.264 encoder chain (VA-API / NVENC first, software fallback)."""
    if preference in ("auto", "vaapi"):
        va_candidates = [
            ("varenderD129postproc", "varenderD129h264enc"),
            ("vapostproc", "vah264enc"),
            ("varenderD128postproc", "varenderD128h264enc"),
            ("varenderD130postproc", "varenderD130h264enc"),
        ]
        for postproc, enc in va_candidates:
            if Gst.ElementFactory.find(postproc) and Gst.ElementFactory.find(enc):
                enc_desc = _format_elem_props(
                    enc, {"bitrate": bitrate, "key-int-max": 60, "target-usage": 7}
                )
                chain = (
                    f"{postproc} ! video/x-raw(memory:VAMemory),format=NV12 ! "
                    f"{enc_desc} ! video/x-h264,profile=constrained-baseline ! "
                    "h264parse config-interval=-1 ! "
                    "video/x-h264,stream-format=byte-stream,alignment=au"
                )
                return f"VA-API hardware ({enc})", chain

        if Gst.ElementFactory.find("vaapipostproc") and Gst.ElementFactory.find("vaapih264enc"):
            enc_desc = _format_elem_props(
                "vaapih264enc",
                {"bitrate": bitrate, "keyframe-period": 60, "rate-control": "cbr"},
            )
            chain = (
                "vaapipostproc ! video/x-raw(memory:VASurface),format=NV12 ! "
                f"{enc_desc} ! video/x-h264,profile=constrained-baseline ! "
                "h264parse config-interval=-1 ! "
                "video/x-h264,stream-format=byte-stream,alignment=au"
            )
            return "VA-API hardware (vaapih264enc)", chain

        if preference == "vaapi":
            raise RuntimeError("VA-API encoder requested, but none found.")

    if preference in ("auto", "nvenc") and Gst.ElementFactory.find("nvh264enc"):
        enc_desc = _format_elem_props(
            "nvh264enc",
            {"bitrate": bitrate, "gop-size": 60, "zerolatency": True, "preset": "low-latency-hq"},
        )
        chain = (
            "videoconvert n-threads=4 ! video/x-raw,format=NV12 ! "
            f"{enc_desc} ! video/x-h264,profile=constrained-baseline ! "
            "h264parse config-interval=-1 ! "
            "video/x-h264,stream-format=byte-stream,alignment=au"
        )
        return "NVIDIA NVENC (nvh264enc)", chain
    if preference == "nvenc":
        raise RuntimeError("NVENC encoder requested, but nvh264enc not found.")

    if Gst.ElementFactory.find("x264enc"):
        enc_desc = _format_elem_props(
            "x264enc",
            {
                "tune": "zerolatency",
                "speed-preset": "ultrafast",
                "bitrate": bitrate,
                "key-int-max": 60,
            },
        )
        chain = (
            "videoconvert n-threads=4 ! video/x-raw,format=I420 ! "
            f"{enc_desc} ! video/x-h264,profile=constrained-baseline ! "
            "h264parse config-interval=-1 ! "
            "video/x-h264,stream-format=byte-stream,alignment=au"
        )
        return "Software (x264enc)", chain

    if Gst.ElementFactory.find("openh264enc"):
        enc_desc = _format_elem_props("openh264enc", {"bitrate": bitrate * 1000})
        chain = (
            "videoconvert n-threads=4 ! video/x-raw,format=I420 ! "
            f"{enc_desc} ! h264parse config-interval=-1 ! "
            "video/x-h264,stream-format=byte-stream,alignment=au"
        )
        return "Software (openh264enc)", chain

    raise RuntimeError(
        "No supported H.264 encoder found (checked VA-API, NVENC, x264enc, openh264enc). "
        "Install gstreamer1.0-plugins-ugly or gstreamer1.0-plugins-bad."
    )


def setup_adb_reverse(port: int, serial: str | None = None) -> bool:
    """Attempt to run 'adb reverse tcp:<port> tcp:<port>' if an ADB device is ready."""
    if not serial or shutil.which("adb") is None:
        return False
    try:
        res = _run_adb(["reverse", f"tcp:{port}", f"tcp:{port}"], timeout=5, serial=serial)
        if res.returncode == 0:
            return True
        err = res.stderr.strip() or res.stdout.strip()
        print(f"adb reverse note: {err}", file=sys.stderr)
        return False
    except (FileNotFoundError, subprocess.SubprocessError) as exc:
        print(f"adb reverse note: {exc}", file=sys.stderr)
        return False


class VirtualDisplayServer:
    """Manages Mutter virtual monitor, PipeWire->H.264 appsink, and WebSocket server."""

    def __init__(
        self,
        host: str,
        port: int,
        width: int,
        height: int,
        fps: int,
        encoder: str = "auto",
        bitrate: int = 4000,
        open_browser: bool = True,
        audio: bool = False,
        device_name: str | None = None,
        adb_serial: str | None = None,
        requested_serial: str | None = None,
        tap_xy: tuple[int, int] = (400, 400),
        adb_note: str | None = None,
        use_tui: bool = True,
    ) -> None:
        self.host = host
        self.port = port
        self.width = width
        self.height = height
        self.fps = fps
        self.bitrate = bitrate
        self.encoder_label, self.encoder_chain = select_encoder_chain(encoder, bitrate)
        self._open_on_device = open_browser
        self._audio_requested = audio
        self._device_label = device_name or "Device"
        self._adb_serial = adb_serial
        self._requested_serial = requested_serial
        self._tap_xy = tap_xy
        self._adb_note = adb_note
        self._adb_lock = threading.Lock()
        self._adb_watcher_id: int | None = None
        self._browser_opened_once = False

        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        preflight_check(self.bus)
        self.session_path: str | None = None
        self.stream_path: str | None = None
        self.monitor_session_path: str | None = None
        self.monitor_stream_path: str | None = None
        self.virtual_pipeline: Gst.Pipeline | None = None
        self.pipeline: Gst.Pipeline | None = None
        self.appsink: Gst.Element | None = None
        self._connectors_before: set[str] = set()
        self._virtual_node_id: int | None = None
        self._monitor_retries = 0
        self._connector_name = "Meta-Virtual"

        self._audio_lock = threading.Lock()
        self._audio_enabled = False
        self._audio_pipeline: Gst.Pipeline | None = None
        self._virtual_sink_id: str | None = None
        self._prev_sink_id: str | None = None

        self.loop = GLib.MainLoop()
        self._signal_subs: list[int] = []
        self._stopped = False

        self.async_loop: asyncio.AbstractEventLoop | None = None
        self._server_thread: threading.Thread | None = None
        self._runner: web.AppRunner | None = None
        self._active_ws: web.WebSocketResponse | None = None
        self._active_queue: asyncio.Queue[tuple[int, bytes]] | None = None
        self._ws_lock = threading.Lock()
        self._ws_token = secrets.token_urlsafe(24)
        self._token_lock = threading.Lock()
        self._launch_token: str | None = None
        self._gop_lock = threading.Lock()
        self._gop_packets: list[bytes] = []
        self._adb_active = False
        self._prev_stay_on: str | None = None
        self._last_fs_tap = 0.0
        self._fs_triggered_for_conn = False

        self._stats_window_start = time.monotonic()
        self._stats_frames = 0
        self._stats_bytes = 0

        self.tui: TerminalUI | None = None
        if use_tui:
            state = DisplayState(
                device_name=device_name or "No ADB device (fallback)",
                resolution=f"{width}x{height}",
                fps_target=fps,
                bitrate_kbps=bitrate,
                encoder_label=self.encoder_label,
                audio_enabled=audio,
                port=port,
            )
            self.tui = TerminalUI(
                state=state,
                on_open_browser=self._launch_device_browser,
                on_force_keyframe=lambda: GLib.idle_add(self._force_keyframe),
                on_toggle_audio=self._toggle_audio_async,
                on_quit=lambda: GLib.idle_add(self._request_quit),
            )

    def _request_quit(self) -> bool:
        self.stop()
        return GLib.SOURCE_REMOVE

    def _log(self, message: str, err: bool = False) -> None:
        if self.tui is not None:
            self.tui.log_event(message)
        else:
            print(message, file=sys.stderr if err else sys.stdout)

    def _get_connectors(self) -> set[str]:
        state = self.bus.call_sync(
            DISPLAY_CONFIG_BUS,
            DISPLAY_CONFIG_PATH,
            DISPLAY_CONFIG_IFACE,
            "GetCurrentState",
            None,
            None,
            Gio.DBusCallFlags.NONE,
            -1,
            None,
        ).unpack()
        return {mon[0][0] for mon in state[1]}

    def start(self) -> None:
        """Start the Mutter virtual monitor and HTTP/WebSocket server."""
        if self.tui is not None:
            self.tui.start()
            if self._adb_note:
                self._log(self._adb_note)
            self._log("Creating GNOME virtual monitor...")

        self._connectors_before = self._get_connectors()
        res = self.bus.call_sync(
            SCREENCAST_BUS_NAME,
            SCREENCAST_OBJ_PATH,
            SCREENCAST_IFACE,
            "CreateSession",
            GLib.Variant("(a{sv})", ({},)),
            GLib.VariantType("(o)"),
            Gio.DBusCallFlags.NONE,
            -1,
            None,
        )
        self.session_path = res.unpack()[0]

        self._signal_subs.append(
            self.bus.signal_subscribe(
                SCREENCAST_BUS_NAME,
                SESSION_IFACE,
                "Closed",
                self.session_path,
                None,
                Gio.DBusSignalFlags.NONE,
                self._on_session_closed,
            )
        )

        stream_res = self.bus.call_sync(
            SCREENCAST_BUS_NAME,
            self.session_path,
            SESSION_IFACE,
            "RecordVirtual",
            GLib.Variant(
                "(a{sv})",
                ({"cursor-mode": GLib.Variant("u", CURSOR_MODE_EMBEDDED)},),
            ),
            GLib.VariantType("(o)"),
            Gio.DBusCallFlags.NONE,
            -1,
            None,
        )
        self.stream_path = stream_res.unpack()[0]

        self._signal_subs.append(
            self.bus.signal_subscribe(
                SCREENCAST_BUS_NAME,
                STREAM_IFACE,
                "PipeWireStreamAdded",
                self.stream_path,
                None,
                Gio.DBusSignalFlags.NONE,
                self._on_pipewire_stream_added,
            )
        )

        self.bus.call_sync(
            SCREENCAST_BUS_NAME,
            self.session_path,
            SESSION_IFACE,
            "Start",
            None,
            None,
            Gio.DBusCallFlags.NONE,
            -1,
            None,
        )

        self._start_http_server()
        with self._adb_lock:
            self._ensure_adb_tunnel_locked(log_missing=True)
        if self._adb_watcher_id is None:
            self._adb_watcher_id = GLib.timeout_add_seconds(2, self._schedule_adb_recovery)

    def _has_adb_reverse(self, serial: str) -> bool:
        """Check whether adb reverse is currently forwarding the target port."""
        try:
            res = _run_adb(["reverse", "--list"], timeout=3, serial=serial)
        except Exception:
            return False
        if res.returncode != 0:
            return False
        needle = f"tcp:{self.port}"
        return any(needle in line for line in res.stdout.splitlines())

    def _ensure_adb_tunnel_locked(self, log_missing: bool = False) -> bool:
        """Ensure an authorized ADB device is attached and adb reverse + stay-awake are active."""
        if self._stopped:
            return False
        serial = self._adb_serial
        if serial:
            try:
                res = _run_adb(["get-state"], timeout=2, serial=serial)
                if res.returncode != 0 or res.stdout.strip() != "device":
                    serial = None
            except Exception:
                serial = None

        if not serial:
            try:
                serial, _note = resolve_adb_device(self._requested_serial, wait_seconds=0.0)
            except Exception:
                serial = None
            if serial:
                self._adb_serial = serial
                name, size, tap_xy = detect_adb_device(serial)
                if name:
                    self._device_label = name
                    if self.tui is not None:
                        self.tui.state.device_name = name
                self._tap_xy = tap_xy
                if size and size != (self.width, self.height):
                    self._log(
                        f"Detected {self._device_label} ({size[0]}x{size[1]}); monitor active at {self.width}x{self.height}"
                    )
            else:
                self._adb_serial = None

        if not serial:
            self._adb_active = False
            self._browser_opened_once = False
            if self.tui is not None:
                self.tui.state.adb_tunnel = False
                self.tui.state.stay_awake = False
            if log_missing:
                self._log(f"ADB reverse inactive; run: adb reverse tcp:{self.port} tcp:{self.port}", err=True)
            return False

        was_active = self._adb_active
        has_rev = self._has_adb_reverse(serial)
        if not has_rev:
            has_rev = setup_adb_reverse(self.port, serial=serial)
        self._adb_active = has_rev
        if self.tui is not None:
            self.tui.state.adb_tunnel = has_rev
        if has_rev:
            if not was_active or self._prev_stay_on is None:
                self._enable_adb_stay_awake()
            if not was_active:
                self._log(f"USB tunnel ready on {self._device_label} (adb reverse tcp:{self.port})")
        elif log_missing:
            self._log(f"ADB reverse inactive; run: adb reverse tcp:{self.port} tcp:{self.port}", err=True)
        return has_rev

    def _schedule_adb_recovery(self) -> bool:
        """Periodically verify or recover the ADB tunnel and open the browser on reconnect."""
        if self._stopped:
            self._adb_watcher_id = None
            return GLib.SOURCE_REMOVE
        with self._ws_lock:
            ws = self._active_ws
        if ws is not None and not ws.closed:
            return GLib.SOURCE_CONTINUE

        def _worker() -> None:
            if not self._adb_lock.acquire(blocking=False):
                return
            try:
                if self._stopped:
                    return
                if self._ensure_adb_tunnel_locked(log_missing=False):
                    if (
                        self._open_on_device
                        and not self._browser_opened_once
                        and self.pipeline is not None
                    ):
                        if self._launch_device_browser_locked():
                            self._browser_opened_once = True
            finally:
                self._adb_lock.release()

        threading.Thread(target=_worker, daemon=True).start()
        return GLib.SOURCE_CONTINUE

    def _start_http_server(self) -> None:
        ready = threading.Event()
        err_box: list[BaseException] = []

        def run_server() -> None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            self.async_loop = loop
            try:
                loop.run_until_complete(self._setup_aiohttp())
            except BaseException as exc:
                err_box.append(exc)
                ready.set()
                return
            ready.set()
            try:
                loop.run_forever()
            finally:
                loop.run_until_complete(self._teardown_aiohttp())
                loop.close()

        self._server_thread = threading.Thread(target=run_server, daemon=True)
        self._server_thread.start()
        ready.wait()
        if err_box:
            raise err_box[0]

    async def _setup_aiohttp(self) -> None:
        app = web.Application()
        app.router.add_get("/", self._handle_index)
        app.router.add_get("/ws", self._handle_ws)
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        site = web.TCPSite(self._runner, self.host, self.port)
        await site.start()

    async def _teardown_aiohttp(self) -> None:
        with self._ws_lock:
            ws = self._active_ws
            self._active_ws = None
        if ws is not None and not ws.closed:
            try:
                await ws.send_str("shutdown")
            except Exception:
                pass
            await ws.close()
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None

    def _issue_launch_token(self) -> str:
        """Issue and store a fresh single-use launch token."""
        token = secrets.token_urlsafe(24)
        with self._token_lock:
            self._launch_token = token
        if self.tui is not None and not self._open_on_device:
            self.tui.state.launch_url = f"http://localhost:{self.port}/?token={token}"
        return token

    def _consume_launch_token(self, candidate: str) -> bool:
        """Validate and atomically consume a single-use launch token."""
        if not candidate:
            return False
        with self._token_lock:
            expected = self._launch_token
            if not expected or not hmac.compare_digest(candidate, expected):
                return False
            self._launch_token = None
        if self.tui is not None:
            self.tui.state.launch_url = ""
        return True

    def _is_valid_host(self, request: web.Request) -> bool:
        """Verify the HTTP Host header matches this loopback address and port."""
        hosts = request.headers.getall("Host", [])
        if len(hosts) != 1:
            return False
        host = hosts[0].strip().lower()
        allowed = {f"localhost:{self.port}", f"127.0.0.1:{self.port}"}
        if self.port == 80:
            allowed.update({"localhost", "127.0.0.1"})
        return host in allowed

    def _security_headers(self) -> dict[str, str]:
        """Return standard HTTP security headers for HTML and redirect responses."""
        return {
            "X-Frame-Options": "DENY",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "Cache-Control": "no-store",
            "Content-Security-Policy": (
                "default-src 'self'; "
                "script-src 'unsafe-inline'; "
                "style-src 'unsafe-inline'; "
                f"connect-src 'self' ws://localhost:{self.port} ws://127.0.0.1:{self.port}; "
                "frame-ancestors 'none'"
            ),
        }

    async def _handle_index(self, request: web.Request) -> web.StreamResponse:
        if not self._is_valid_host(request):
            return web.Response(status=403, text="Forbidden")

        cookie_token = request.cookies.get(WS_COOKIE_NAME, "")
        if cookie_token and hmac.compare_digest(cookie_token, self._ws_token):
            html_path = APP_DIR / "index.html"
            return web.Response(
                text=html_path.read_text(encoding="utf-8"),
                content_type="text/html",
                headers=self._security_headers(),
            )

        launch_token = request.query.get("token", "")
        if launch_token and self._consume_launch_token(launch_token):
            resp = web.HTTPFound("/", headers=self._security_headers())
            resp.set_cookie(
                WS_COOKIE_NAME,
                self._ws_token,
                path="/",
                httponly=True,
                samesite="Lax",
            )
            return resp

        stale_html = (
            "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'/>"
            "<meta name='viewport' content='width=device-width,initial-scale=1.0'/>"
            "<title>USB-Display</title>"
            "<style>body{margin:0;height:100vh;display:flex;align-items:center;"
            "justify-content:center;background:#090c12;color:#f8fafc;"
            "font-family:system-ui,-apple-system,sans-serif;text-align:center;padding:24px;}"
            ".card{max-width:440px;padding:24px 28px;border-radius:16px;"
            "background:#111827;border:1px solid #1f2937;}"
            "h1{margin:0 0 10px;font-size:20px;}p{margin:0;color:#94a3b8;font-size:15px;line-height:1.5;}"
            "</style></head><body><div class='card'>"
            "<h1>Session expired</h1>"
            "<p>Please reopen USB-Display from the PC (press [O] in USB-Display or use the one-time URL printed on the PC).</p>"
            "</div></body></html>"
        )
        return web.Response(
            status=403,
            text=stale_html,
            content_type="text/html",
            headers=self._security_headers(),
        )

    async def _handle_ws(self, request: web.Request) -> web.StreamResponse:
        if not self._is_valid_host(request):
            return web.Response(status=403, text="Forbidden")

        origin = request.headers.get("Origin", "")
        allowed_origins = {
            f"http://localhost:{self.port}",
            f"http://127.0.0.1:{self.port}",
        }
        cookie_token = request.cookies.get(WS_COOKIE_NAME, "")
        if origin not in allowed_origins or not hmac.compare_digest(cookie_token, self._ws_token):
            return web.Response(status=403, text="Forbidden")

        ws = web.WebSocketResponse(max_msg_size=4096)
        await ws.prepare(request)

        send_queue: asyncio.Queue[tuple[int, bytes]] = asyncio.Queue(maxsize=200)
        with self._ws_lock:
            if self._active_ws is not None and not self._active_ws.closed:
                await ws.close(code=4009, message=b"Another device is already connected")
                return ws
            with self._gop_lock:
                for pkt in self._gop_packets:
                    send_queue.put_nowait((PKT_VIDEO_KEY, pkt))
            self._active_ws = ws
            self._active_queue = send_queue

        peer = request.remote or "unknown"
        self._fs_triggered_for_conn = False
        if self.tui is not None:
            self.tui.state.client_connected = True
            self.tui.state.client_ip = peer
        self._log(f"{self._device_label} connected ({peer})")
        GLib.idle_add(self._force_keyframe)

        await ws.send_str("audio:on" if self._audio_enabled else "audio:off")

        async def writer_loop() -> None:
            while not ws.closed:
                _pkt_type, pkt = await send_queue.get()
                await ws.send_bytes(pkt)

        writer_task = asyncio.create_task(writer_loop())
        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    if msg.data == "keyframe":
                        GLib.idle_add(self._force_keyframe)
                    elif msg.data == "need_fullscreen":
                        self._trigger_device_fullscreen()
                elif msg.type == WSMsgType.ERROR:
                    self._log(f"WebSocket error: {ws.exception()}", err=True)
        except Exception:
            pass
        finally:
            writer_task.cancel()
            if self.tui is not None:
                self.tui.state.client_connected = False
                self.tui.state.client_ip = "-"
                self.tui.state.live_fps = 0.0
                self.tui.state.throughput_mbps = 0.0
            self._log(f"{self._device_label} disconnected ({peer})")
            with self._ws_lock:
                if self._active_ws is ws:
                    self._active_ws = None
                    self._active_queue = None

        return ws

    def _on_session_closed(self, _conn, _sender, _path, _iface, _signal, _params) -> None:
        self._log("Mutter ScreenCast session closed.")
        self.stop()

    def _on_pipewire_stream_added(
        self, _conn, _sender, _path, _iface, _signal, params: GLib.Variant
    ) -> None:
        node_id = params.unpack()[0]
        self._start_virtual_keepalive(node_id)

    def _start_virtual_keepalive(self, node_id: int) -> None:
        self._virtual_node_id = node_id
        desc = (
            f"pipewiresrc path={node_id} ! "
            f"video/x-raw,width={self.width},height={self.height} ! "
            "fakesink sync=false"
        )
        self.virtual_pipeline = Gst.parse_launch(desc)
        ret = self.virtual_pipeline.set_state(Gst.State.PLAYING)
        if ret == Gst.StateChangeReturn.FAILURE:
            self._log("Failed to start virtual monitor keepalive pipeline.", err=True)
            self.stop()
            return
        self._monitor_retries = 0
        GLib.timeout_add(300, self._start_monitor_capture)

    def _start_monitor_capture(self) -> bool:
        if self._stopped:
            return GLib.SOURCE_REMOVE
        new_connectors = self._get_connectors() - self._connectors_before
        if not new_connectors:
            if self._monitor_retries < 16:
                self._monitor_retries += 1
                GLib.timeout_add(250, self._start_monitor_capture)
                return GLib.SOURCE_REMOVE
            if self._virtual_node_id is not None:
                self._log("Virtual connector not found in DisplayConfig; using RecordVirtual stream.", err=True)
                self._start_pipeline(self._virtual_node_id)
            return GLib.SOURCE_REMOVE

        connector = sorted(new_connectors)[-1]
        self._connector_name = connector
        m_res = self.bus.call_sync(
            SCREENCAST_BUS_NAME,
            SCREENCAST_OBJ_PATH,
            SCREENCAST_IFACE,
            "CreateSession",
            GLib.Variant("(a{sv})", ({},)),
            GLib.VariantType("(o)"),
            Gio.DBusCallFlags.NONE,
            -1,
            None,
        )
        self.monitor_session_path = m_res.unpack()[0]

        m_stream = self.bus.call_sync(
            SCREENCAST_BUS_NAME,
            self.monitor_session_path,
            SESSION_IFACE,
            "RecordMonitor",
            GLib.Variant(
                "(sa{sv})",
                (connector, {"cursor-mode": GLib.Variant("u", CURSOR_MODE_EMBEDDED)}),
            ),
            GLib.VariantType("(o)"),
            Gio.DBusCallFlags.NONE,
            -1,
            None,
        )
        self.monitor_stream_path = m_stream.unpack()[0]

        self._signal_subs.append(
            self.bus.signal_subscribe(
                SCREENCAST_BUS_NAME,
                STREAM_IFACE,
                "PipeWireStreamAdded",
                self.monitor_stream_path,
                None,
                Gio.DBusSignalFlags.NONE,
                self._on_monitor_stream_added,
            )
        )

        self.bus.call_sync(
            SCREENCAST_BUS_NAME,
            self.monitor_session_path,
            SESSION_IFACE,
            "Start",
            None,
            None,
            Gio.DBusCallFlags.NONE,
            -1,
            None,
        )
        return GLib.SOURCE_REMOVE

    def _on_monitor_stream_added(
        self, _conn, _sender, _path, _iface, _signal, params: GLib.Variant
    ) -> None:
        node_id = params.unpack()[0]
        self._start_pipeline(node_id)

    def _start_pipeline(self, node_id: int) -> None:
        keepalive_ms = max(16, int(1000 / max(1, self.fps)))
        pipeline_desc = (
            f"pipewiresrc path={node_id} do-timestamp=true keepalive-time={keepalive_ms} ! "
            f"video/x-raw,format=BGRx,width={self.width},height={self.height} ! "
            f"queue leaky=downstream max-size-buffers=1 max-size-time=0 max-size-bytes=0 ! "
            f"{self.encoder_chain} ! "
            "appsink name=sink emit-signals=true sync=false max-buffers=4 drop=false"
        )
        self.pipeline = Gst.parse_launch(pipeline_desc)
        self.appsink = self.pipeline.get_by_name("sink")
        self.appsink.connect("new-sample", self._on_new_sample)

        gst_bus = self.pipeline.get_bus()
        gst_bus.add_signal_watch()
        gst_bus.connect("message", self._on_gst_message)

        ret = self.pipeline.set_state(Gst.State.PLAYING)
        if ret == Gst.StateChangeReturn.FAILURE:
            self._log("Failed to start GStreamer pipeline.", err=True)
            self.stop()
            return

        no_open_url: str | None = None
        if not self._open_on_device:
            tok = self._issue_launch_token()
            no_open_url = f"http://localhost:{self.port}/?token={tok}"

        if self.tui is not None:
            self.tui.state.monitor_name = self._connector_name
            self.tui.state.monitor_active = True
            self._log(
                f"Virtual monitor {self._connector_name} active ({self.width}x{self.height} @ {self.fps} fps)"
            )
        else:
            print(f"Virtual monitor active: {self.width}x{self.height} @ {self.fps} fps (cursor embedded)")
            print(f"Encoder: {self.encoder_label}")
            if not self._adb_active:
                print(f"Run in another terminal if using USB debugging: adb reverse tcp:{self.port} tcp:{self.port}")
            if no_open_url:
                print(f"Open on {self._device_label} (one-time URL): {no_open_url}")
            else:
                print(f"Open on {self._device_label} (Chrome): http://localhost:{self.port}")
            print("Press Ctrl+C to stop and remove the virtual monitor.")

        if self._adb_active and self._open_on_device:
            self._launch_device_browser()
        if self._audio_requested:
            self._toggle_audio_async(force_state=True)

    def _force_keyframe(self) -> bool:
        if self.appsink is None:
            return GLib.SOURCE_REMOVE
        sink_pad = self.appsink.get_static_pad("sink")
        if sink_pad is None:
            return GLib.SOURCE_REMOVE
        peer = sink_pad.get_peer()
        if peer is None:
            return GLib.SOURCE_REMOVE
        structure = Gst.Structure.new_empty("GstForceKeyUnit")
        structure.set_value("all-headers", True)
        event = Gst.Event.new_custom(Gst.EventType.CUSTOM_UPSTREAM, structure)
        peer.send_event(event)
        return GLib.SOURCE_REMOVE

    def _on_new_sample(self, sink: Gst.Element) -> Gst.FlowReturn:
        sample = sink.emit("pull-sample")
        if sample is None:
            return Gst.FlowReturn.OK

        buf = sample.get_buffer()
        if buf is None:
            return Gst.FlowReturn.OK

        ok, map_info = buf.map(Gst.MapFlags.READ)
        if not ok:
            return Gst.FlowReturn.OK

        try:
            is_key = 0 if buf.has_flags(Gst.BufferFlags.DELTA_UNIT) else 1
            pkt_type = PKT_VIDEO_KEY if is_key else PKT_VIDEO_DELTA
            pts_us = (
                buf.pts // 1000
                if buf.pts != Gst.CLOCK_TIME_NONE
                else int(time.monotonic() * 1_000_000)
            )
            packet = FRAME_HEADER.pack(pkt_type, pts_us) + bytes(map_info.data)
        finally:
            buf.unmap(map_info)

        with self._gop_lock:
            if is_key:
                self._gop_packets = [packet]
            elif self._gop_packets and len(self._gop_packets) < 60:
                self._gop_packets.append(packet)

        with self._ws_lock:
            ws = self._active_ws
            queue = self._active_queue
        if ws is not None and not ws.closed and queue is not None and self.async_loop is not None:
            self.async_loop.call_soon_threadsafe(self._enqueue_packet, queue, packet, pkt_type)
            self._stats_frames += 1
            self._stats_bytes += len(packet)
            if self.tui is not None:
                self.tui.state.frames_sent += 1

        now = time.monotonic()
        elapsed = now - self._stats_window_start
        if elapsed >= 1.0:
            if self.tui is not None:
                self.tui.state.live_fps = self._stats_frames / elapsed
                self.tui.state.throughput_mbps = (self._stats_bytes * 8.0) / (elapsed * 1_000_000.0)
            self._stats_window_start = now
            self._stats_frames = 0
            self._stats_bytes = 0

        return Gst.FlowReturn.OK

    def _on_new_audio_sample(self, sink: Gst.Element) -> Gst.FlowReturn:
        sample = sink.emit("pull-sample")
        if sample is None:
            return Gst.FlowReturn.OK

        with self._ws_lock:
            ws = self._active_ws
            queue = self._active_queue
        if ws is None or ws.closed or queue is None or self.async_loop is None:
            return Gst.FlowReturn.OK

        buf = sample.get_buffer()
        if buf is None:
            return Gst.FlowReturn.OK

        ok, map_info = buf.map(Gst.MapFlags.READ)
        if not ok:
            return Gst.FlowReturn.OK

        try:
            pts_us = (
                buf.pts // 1000
                if buf.pts != Gst.CLOCK_TIME_NONE
                else int(time.monotonic() * 1_000_000)
            )
            packet = FRAME_HEADER.pack(PKT_AUDIO_OPUS, pts_us) + bytes(map_info.data)
        finally:
            buf.unmap(map_info)

        self.async_loop.call_soon_threadsafe(
            self._enqueue_packet, queue, packet, PKT_AUDIO_OPUS
        )
        return Gst.FlowReturn.OK

    def _enqueue_packet(
        self, queue: asyncio.Queue[tuple[int, bytes]], packet: bytes, pkt_type: int
    ) -> None:
        if queue.full():
            if pkt_type == PKT_AUDIO_OPUS:
                return
            while not queue.empty():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    break
            if pkt_type != PKT_VIDEO_KEY:
                GLib.idle_add(self._force_keyframe)
                return
        try:
            queue.put_nowait((pkt_type, packet))
        except asyncio.QueueFull:
            pass

    def _launch_device_browser(self) -> None:
        """Ensure the ADB tunnel is up and launch the viewer URL on the device."""

        def _launch() -> None:
            with self._adb_lock:
                if self._stopped:
                    return
                if not self._ensure_adb_tunnel_locked(log_missing=False):
                    self._log("No authorized ADB device to launch browser on.", err=True)
                    return
                if self._launch_device_browser_locked():
                    self._browser_opened_once = True

        threading.Thread(target=_launch, daemon=True).start()

    def _launch_device_browser_locked(self) -> bool:
        """Open the localhost display URL in Chrome Custom Tabs on the connected ADB device."""
        if not self._adb_serial or self._stopped:
            return False
        token = self._issue_launch_token()
        launch_url = f"http://localhost:{self.port}/?token={token}"
        display_url = f"http://localhost:{self.port}"
        try:
            _run_adb(["shell", "input", "keyevent", "KEYCODE_WAKEUP"], timeout=3, serial=self._adb_serial)
            res = _run_adb(
                [
                    "shell",
                    "am",
                    "start",
                    "-p",
                    "com.android.chrome",
                    "-a",
                    "android.intent.action.VIEW",
                    "--ez",
                    "android.support.customtabs.extra.SESSION",
                    "true",
                    "-d",
                    launch_url,
                ],
                timeout=5,
                serial=self._adb_serial,
            )
            if res.returncode != 0:
                res = _run_adb(
                    [
                        "shell",
                        "am",
                        "start",
                        "-a",
                        "android.intent.action.VIEW",
                        "-d",
                        launch_url,
                    ],
                    timeout=5,
                    serial=self._adb_serial,
                )
            if res.returncode != 0:
                return False
            self._log(f"Launched {display_url} on {self._device_label}")
            with self._ws_lock:
                was_already_connected = self._active_ws is not None
            if was_already_connected:
                time.sleep(1.5)
                if not self._stopped and not self._fs_triggered_for_conn:
                    self._trigger_device_fullscreen()
            return True
        except Exception:
            return False

    def _is_custom_tab_focused(self) -> bool:
        """Return True if Chrome CustomTabActivity is currently the focused Android window."""
        if not self._adb_serial:
            return False
        win = _run_adb(["shell", "dumpsys", "window", "displays"], timeout=3, serial=self._adb_serial)
        if win.returncode != 0:
            return False
        for line in win.stdout.splitlines():
            if "mCurrentFocus" in line:
                return "CustomTabActivity" in line
        return False

    def _trigger_device_fullscreen(self) -> None:
        """Trigger fullscreen via ADB tap only when CustomTabActivity is focused."""
        if not (self._adb_active and self._open_on_device and self._adb_serial):
            return
        now = time.monotonic()
        if now - self._last_fs_tap < 2.0:
            return
        self._last_fs_tap = now

        def _tap() -> None:
            try:
                if self._stopped or not self._is_custom_tab_focused():
                    return
                self._fs_triggered_for_conn = True
                tx, ty = self._tap_xy
                _run_adb(["shell", "input", "tap", str(tx), str(ty)], timeout=3, serial=self._adb_serial)
                self._log(f"Triggered fullscreen on {self._device_label}")
            except Exception:
                pass

        threading.Thread(target=_tap, daemon=True).start()

    def _enable_adb_stay_awake(self) -> None:
        if not self._adb_serial:
            return
        try:
            if self._prev_stay_on is None:
                prev = _run_adb(
                    ["shell", "settings", "get", "global", "stay_on_while_plugged_in"],
                    timeout=3,
                    serial=self._adb_serial,
                )
                if prev.returncode != 0:
                    return
                val = prev.stdout.strip()
                self._prev_stay_on = val if val and val != "null" else "0"
            try:
                prev_int = int(self._prev_stay_on)
            except ValueError:
                prev_int = 0
            target = str(prev_int | 3)
            _run_adb(
                ["shell", "settings", "put", "global", "stay_on_while_plugged_in", target],
                timeout=3,
                serial=self._adb_serial,
            )
            if self.tui is not None:
                self.tui.state.stay_awake = True
        except Exception:
            pass

    def _restore_adb_stay_awake(self) -> None:
        if self._prev_stay_on is None or not self._adb_serial:
            return
        try:
            _run_adb(
                ["shell", "settings", "put", "global", "stay_on_while_plugged_in", self._prev_stay_on],
                timeout=3,
                serial=self._adb_serial,
            )
        except Exception:
            pass
        self._prev_stay_on = None

    def _close_device_tab_and_home(self) -> None:
        """Close the Chrome Custom Tab opened by USB-Display and return to Home screen."""
        if not self._adb_serial:
            return
        try:
            time.sleep(0.25)
            for _ in range(2):
                if not self._is_custom_tab_focused():
                    break
                _run_adb(["shell", "input", "keyevent", "KEYCODE_BACK"], timeout=3, serial=self._adb_serial)
                time.sleep(0.35)
            _run_adb(["shell", "input", "keyevent", "KEYCODE_HOME"], timeout=3, serial=self._adb_serial)
        except Exception:
            pass

    def _notify_audio_state(self, enabled: bool) -> None:
        with self._ws_lock:
            ws = self._active_ws
        if ws is None or ws.closed or self.async_loop is None:
            return
        msg = "audio:on" if enabled else "audio:off"
        asyncio.run_coroutine_threadsafe(ws.send_str(msg), self.async_loop)

    def _toggle_audio_async(self, force_state: bool | None = None) -> None:
        def _worker() -> None:
            with self._audio_lock:
                target = (not self._audio_enabled) if force_state is None else force_state
                if target == self._audio_enabled:
                    return
                if target:
                    self._enable_audio_locked()
                else:
                    self._disable_audio_locked()

        threading.Thread(target=_worker, daemon=True).start()

    def _find_virtual_sinks(self) -> list[str]:
        res = subprocess.run(
            ["pw-dump"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=3, check=False
        )
        if res.returncode != 0:
            return []
        try:
            dump = json.loads(res.stdout)
        except json.JSONDecodeError:
            return []
        return [
            str(obj["id"])
            for obj in dump
            if obj.get("type") == "PipeWire:Interface:Node"
            and obj.get("info", {}).get("props", {}).get("node.name") == VIRTUAL_SINK_NAME
        ]

    def _get_default_sink_id(self) -> str | None:
        res = subprocess.run(
            ["wpctl", "inspect", "@DEFAULT_AUDIO_SINK@"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        if res.returncode != 0:
            return None
        for line in res.stdout.splitlines():
            if line.startswith("id "):
                return line.split(",")[0].split()[1]
        return None

    def _enable_audio_locked(self) -> None:
        if self._stopped:
            return
        missing_pw = [cmd for cmd in ("pw-cli", "pw-dump", "wpctl") if shutil.which(cmd) is None]
        if missing_pw:
            self._log(
                f"Audio unavailable: missing PipeWire/WirePlumber tools ({', '.join(missing_pw)}).",
                err=True,
            )
            return
        if not (Gst.ElementFactory.find("pipewiresrc") and Gst.ElementFactory.find("opusenc")):
            self._log("Audio unavailable: pipewiresrc or opusenc plugin missing.", err=True)
            return

        for old_id in self._find_virtual_sinks():
            subprocess.run(["pw-cli", "destroy", old_id], stdin=subprocess.DEVNULL, capture_output=True, timeout=3, check=False)

        prev_id = self._get_default_sink_id()
        self._prev_sink_id = prev_id

        create_res = subprocess.run(
            [
                "pw-cli",
                "create-node",
                "adapter",
                f"{{ factory.name=support.null-audio-sink node.name={VIRTUAL_SINK_NAME} "
                f'node.description="USB-Display ({self._device_label})" media.class=Audio/Sink '
                f"monitor.channel-volumes=true object.linger=true audio.position=[FL,FR] }}",
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        if create_res.returncode != 0:
            self._log(f"Audio sink creation failed: {create_res.stderr.strip()}", err=True)
            return

        time.sleep(0.25)
        sink_ids = self._find_virtual_sinks()
        if not sink_ids:
            self._log("Audio sink created but not visible in PipeWire.", err=True)
            return

        self._virtual_sink_id = sink_ids[-1]
        subprocess.run(
            ["wpctl", "set-default", self._virtual_sink_id],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=3,
            check=False,
        )

        desc = (
            f"pipewiresrc target-object={VIRTUAL_SINK_NAME} "
            'stream-properties="p,media.type=Audio,media.category=Capture,'
            "media.class=Stream/Input/Audio/Internal,stream.capture.sink=true,"
            'node.passive=true,node.virtual=true,node.dont-fallback=true" ! '
            "audio/x-raw,format=F32LE,channels=2,rate=48000 ! "
            "audioconvert ! audioresample ! "
            "opusenc frame-size=20 bitrate=128000 ! "
            "appsink name=asink emit-signals=true sync=false max-buffers=4 drop=true"
        )
        pipe = Gst.parse_launch(desc)
        asink = pipe.get_by_name("asink")
        asink.connect("new-sample", self._on_new_audio_sample)
        if pipe.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
            pipe.set_state(Gst.State.NULL)
            self._cleanup_virtual_sink_locked()
            self._log("Failed to start audio capture pipeline.", err=True)
            return

        self._audio_pipeline = pipe
        self._audio_enabled = True
        if self.tui is not None:
            self.tui.state.audio_enabled = True
        self._notify_audio_state(True)
        self._log(f"Audio ON (desktop playback routed to {self._device_label}; no mic)")

    def _cleanup_virtual_sink_locked(self) -> None:
        if self._prev_sink_id:
            subprocess.run(
                ["wpctl", "set-default", self._prev_sink_id],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=3,
                check=False,
            )
            self._prev_sink_id = None
        if self._virtual_sink_id:
            subprocess.run(
                ["pw-cli", "destroy", self._virtual_sink_id],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=3,
                check=False,
            )
            self._virtual_sink_id = None

    def _disable_audio_locked(self) -> None:
        if self._audio_pipeline is not None:
            self._audio_pipeline.set_state(Gst.State.NULL)
            self._audio_pipeline = None
        self._cleanup_virtual_sink_locked()
        self._audio_enabled = False
        if self.tui is not None:
            self.tui.state.audio_enabled = False
        self._notify_audio_state(False)
        self._log("Audio OFF (system output restored)")

    def _on_gst_message(self, _bus: Gst.Bus, message: Gst.Message) -> None:
        if message.type == Gst.MessageType.ERROR:
            err, debug = message.parse_error()
            self._log(f"GStreamer error: {err} ({debug})", err=True)
            self.stop()
        elif message.type == Gst.MessageType.EOS:
            self._log("GStreamer stream ended (EOS).")
            self.stop()

    def stop(self) -> None:
        """Stop WebSocket server, GStreamer pipeline, adb reverse, and virtual monitor."""
        if self._stopped:
            return
        self._stopped = True

        if self._adb_watcher_id is not None:
            GLib.source_remove(self._adb_watcher_id)
            self._adb_watcher_id = None

        if self.tui is not None:
            self.tui.stop()
            self.tui = None

        with self._audio_lock:
            if self._audio_enabled or self._audio_pipeline is not None or self._virtual_sink_id is not None:
                self._disable_audio_locked()

        if self.async_loop is not None and self.async_loop.is_running():
            self.async_loop.call_soon_threadsafe(self.async_loop.stop)
        if self._server_thread is not None:
            self._server_thread.join(timeout=2.0)

        if self._adb_active:
            if self._open_on_device:
                self._close_device_tab_and_home()
            self._restore_adb_stay_awake()
            try:
                _run_adb(["reverse", "--remove", f"tcp:{self.port}"], timeout=3, serial=self._adb_serial)
            except Exception:
                pass

        if self.pipeline is not None:
            self.pipeline.set_state(Gst.State.NULL)
            self.pipeline = None

        if self.virtual_pipeline is not None:
            self.virtual_pipeline.set_state(Gst.State.NULL)
            self.virtual_pipeline = None

        for sub_id in self._signal_subs:
            self.bus.signal_unsubscribe(sub_id)
        self._signal_subs.clear()

        for sess_path in (self.monitor_session_path, self.session_path):
            if sess_path is not None:
                try:
                    self.bus.call_sync(
                        SCREENCAST_BUS_NAME,
                        sess_path,
                        SESSION_IFACE,
                        "Stop",
                        None,
                        None,
                        Gio.DBusCallFlags.NONE,
                        -1,
                        None,
                    )
                except GLib.Error as exc:
                    print(f"Note during session stop: {exc.message}", file=sys.stderr)
        self.monitor_session_path = None
        self.session_path = None

        if self.loop.is_running():
            self.loop.quit()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Turn a device into an extended second monitor over USB (adb reverse)."
    )
    parser.add_argument(
        "--resolution",
        type=parse_resolution,
        default="auto",
        help="Virtual monitor resolution as WxH or 'auto' (default: auto via ADB, fallback 1920x1080)",
    )
    parser.add_argument(
        "--fps",
        type=int,
        default=30,
        help="Target framerate in FPS (default: 30)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8443,
        help="Local port for adb reverse / browser (default: 8443)",
    )
    parser.add_argument(
        "--encoder",
        choices=["auto", "vaapi", "nvenc", "x264"],
        default="auto",
        help="Video encoder selection (default: auto)",
    )
    parser.add_argument(
        "--bitrate",
        type=int,
        default=4000,
        help="Target video bitrate in kbps (default: 4000)",
    )
    parser.add_argument(
        "--serial",
        default=None,
        help="Target ADB device serial when multiple devices are connected",
    )
    parser.add_argument(
        "--audio",
        action="store_true",
        help="Start with desktop playback audio streamed to the device (toggle live with [A])",
    )
    parser.add_argument(
        "--no-open",
        action="store_true",
        help="Do not automatically open the URL on the connected device",
    )
    parser.add_argument(
        "--no-tui",
        action="store_true",
        help="Disable the full-screen terminal UI dashboard and print plain logs",
    )
    args = parser.parse_args()
    if not (1 <= args.port <= 65535):
        parser.error("--port must be between 1 and 65535")
    if not (1 <= args.fps <= 120):
        parser.error("--fps must be between 1 and 120")
    if not (100 <= args.bitrate <= 50000):
        parser.error("--bitrate must be between 100 and 50000 kbps")
    if args.serial is not None and not re.fullmatch(r"[A-Za-z0-9.:_-]+", args.serial):
        parser.error("--serial contains unsupported characters")
    use_tui = (not args.no_tui) and sys.stdout.isatty()

    os.environ.setdefault("VK_DRIVER_FILES", "/dev/null")
    os.environ.setdefault("VK_ICD_FILENAMES", "/dev/null")
    Gst.init(None)
    try:
        adb_serial, adb_note = resolve_adb_device(args.serial)
        device_name, detected_size, tap_xy = detect_adb_device(adb_serial)
        if not use_tui:
            if adb_note:
                print(adb_note)
            if device_name:
                size_note = f"{detected_size[0]}x{detected_size[1]}" if detected_size else "unknown size"
                print(f"Connected device: {device_name} ({size_note})")

        if args.resolution is None:
            width, height = detected_size if detected_size is not None else (1920, 1080)
        else:
            width, height = args.resolution

        server = VirtualDisplayServer(
            host="127.0.0.1",
            port=args.port,
            width=width,
            height=height,
            fps=args.fps,
            encoder=args.encoder,
            bitrate=args.bitrate,
            open_browser=not args.no_open,
            audio=args.audio,
            device_name=device_name,
            adb_serial=adb_serial,
            requested_serial=args.serial,
            tap_xy=tap_xy,
            adb_note=adb_note,
            use_tui=use_tui,
        )
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    def handle_signal() -> bool:
        if not use_tui:
            print("\nStopping virtual display...")
        server.stop()
        return GLib.SOURCE_REMOVE

    if GLibUnix is not None:
        GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, handle_signal)
        GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, handle_signal)
    else:
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, handle_signal)
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, handle_signal)

    try:
        server.start()
        server.loop.run()
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        server.stop()
        return 1

    print("Virtual monitor removed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
