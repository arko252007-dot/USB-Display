"""Full-screen ANSI terminal dashboard for USB-Display."""

from collections import deque
from dataclasses import dataclass, field
import os
import re
import select
import shutil
import signal
import sys
import termios
import threading
import time
import tty
from typing import Callable

ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")

RESET = "\x1b[0m"
BOLD = "\x1b[1m"
DIM = "\x1b[2m"
CYAN = "\x1b[38;5;45m"
BLUE = "\x1b[38;5;39m"
GREEN = "\x1b[38;5;46m"
YELLOW = "\x1b[38;5;220m"
RED = "\x1b[38;5;196m"
SLATE = "\x1b[38;5;244m"
WHITE = "\x1b[38;5;255m"
BG_BAR = "\x1b[48;5;236m"


def _visible_len(text: str) -> int:
    return len(ANSI_RE.sub("", text))


def _pad_ansi(text: str, width: int) -> str:
    vis = _visible_len(text)
    if vis > width:
        plain = ANSI_RE.sub("", text)
        return plain[: max(0, width - 1)] + ("…" if width > 0 else "")
    return text + (" " * (width - vis))


@dataclass
class DisplayState:
    """Thread-safe snapshot of USB-Display status for TUI rendering."""

    device_name: str = "Detecting..."
    resolution: str = "1280x800"
    fps_target: int = 30
    bitrate_kbps: int = 4000
    encoder_label: str = "Auto"
    monitor_name: str = "Initializing..."
    monitor_active: bool = False
    audio_enabled: bool = False
    adb_tunnel: bool = False
    port: int = 8443
    launch_url: str = ""
    stay_awake: bool = False
    client_connected: bool = False
    client_ip: str = "-"
    live_fps: float = 0.0
    throughput_mbps: float = 0.0
    frames_sent: int = 0
    started_at: float = field(default_factory=time.monotonic)
    events: deque[str] = field(default_factory=lambda: deque(maxlen=8))


class TerminalUI:
    """Full-screen alternate-buffer TUI with non-blocking single-key shortcuts."""

    def __init__(
        self,
        state: DisplayState,
        on_open_browser: Callable[[], None],
        on_force_keyframe: Callable[[], None],
        on_toggle_audio: Callable[[], None],
        on_quit: Callable[[], None],
    ) -> None:
        self.state = state
        self._on_open_browser = on_open_browser
        self._on_force_keyframe = on_force_keyframe
        self._on_toggle_audio = on_toggle_audio
        self._on_quit = on_quit

        self._lock = threading.Lock()
        self._running = False
        self._stop_event = threading.Event()
        self._render_thread: threading.Thread | None = None
        self._input_thread: threading.Thread | None = None
        self._old_termios: list | None = None
        self._prev_winch = None

    def start(self) -> None:
        """Enter alternate screen, hide cursor, and start render/input loops."""
        if self._running:
            return
        self._running = True
        self._stop_event.clear()

        if sys.stdin.isatty():
            fd = sys.stdin.fileno()
            self._old_termios = termios.tcgetattr(fd)
            tty.setcbreak(fd)

        sys.stdout.write("\x1b[?1049h\x1b[?25l\x1b[2J\x1b[H")
        sys.stdout.flush()

        self._prev_winch = signal.getsignal(signal.SIGWINCH)
        signal.signal(signal.SIGWINCH, self._on_resize)

        self._render()
        self._render_thread = threading.Thread(target=self._render_loop, daemon=True)
        self._render_thread.start()

        if sys.stdin.isatty():
            self._input_thread = threading.Thread(target=self._input_loop, daemon=True)
            self._input_thread.start()

    def stop(self) -> None:
        """Restore terminal cursor, screen buffer, and tty mode."""
        if not self._running:
            return
        self._running = False
        self._stop_event.set()

        if self._prev_winch is not None:
            try:
                signal.signal(signal.SIGWINCH, self._prev_winch)
            except Exception:
                pass
            self._prev_winch = None

        if self._old_termios is not None and sys.stdin.isatty():
            try:
                termios.tcsetattr(sys.stdin.fileno(), termios.TCSANOW, self._old_termios)
            except Exception:
                pass
            self._old_termios = None

        sys.stdout.write("\x1b[?25h\x1b[?1049l")
        sys.stdout.flush()

    def log_event(self, message: str) -> None:
        """Append a timestamped event line to the TUI event log."""
        ts = time.strftime("%H:%M:%S")
        with self._lock:
            self.state.events.append(f"{SLATE}[{ts}]{RESET} {message}")

    def _on_resize(self, _signum: int, _frame) -> None:
        if self._running:
            self._render()

    def _render_loop(self) -> None:
        while not self._stop_event.wait(0.25):
            if self._running:
                self._render()

    def _input_loop(self) -> None:
        fd = sys.stdin.fileno()
        while not self._stop_event.is_set():
            try:
                ready, _, _ = select.select([fd], [], [], 0.2)
            except (OSError, ValueError):
                break
            if not ready:
                continue
            try:
                ch = os.read(fd, 1).decode("utf-8", errors="ignore").lower()
            except OSError:
                break
            if ch == "q":
                self._on_quit()
                break
            elif ch == "o":
                self._on_open_browser()
            elif ch == "k":
                self._on_force_keyframe()
            elif ch == "a":
                self._on_toggle_audio()

    def _box(self, title: str, rows: list[str], box_w: int, accent: str = CYAN) -> list[str]:
        inner_w = max(10, box_w - 4)
        title_str = f" {title} " if title else ""
        top_fill = max(0, box_w - 3 - len(title_str))
        lines = [
            f"{accent}╭─{BOLD}{WHITE}{title_str}{RESET}{accent}{'─' * top_fill}╮{RESET}"
        ]
        for r in rows:
            lines.append(f"{accent}│{RESET} {_pad_ansi(r, inner_w)} {accent}│{RESET}")
        lines.append(f"{accent}╰{'─' * (box_w - 2)}╯{RESET}")
        return lines

    def _render(self) -> None:
        term = shutil.get_terminal_size((100, 30))
        cols, rows = term.columns, term.lines
        content_w = min(max(cols - 4, 48), 116)
        left_pad = " " * max(0, (cols - content_w) // 2)

        with self._lock:
            st = DisplayState(
                device_name=self.state.device_name,
                resolution=self.state.resolution,
                fps_target=self.state.fps_target,
                bitrate_kbps=self.state.bitrate_kbps,
                encoder_label=self.state.encoder_label,
                monitor_name=self.state.monitor_name,
                monitor_active=self.state.monitor_active,
                audio_enabled=self.state.audio_enabled,
                adb_tunnel=self.state.adb_tunnel,
                port=self.state.port,
                launch_url=self.state.launch_url,
                stay_awake=self.state.stay_awake,
                client_connected=self.state.client_connected,
                client_ip=self.state.client_ip,
                live_fps=self.state.live_fps,
                throughput_mbps=self.state.throughput_mbps,
                frames_sent=self.state.frames_sent,
                started_at=self.state.started_at,
                events=deque(self.state.events),
            )

        elapsed = int(max(0, time.monotonic() - st.started_at))
        uptime = f"{elapsed // 3600:02d}:{(elapsed % 3600) // 60:02d}:{elapsed % 60:02d}"

        banner = [
            f"{CYAN}{BOLD}  ██╗   ██╗███████╗██████╗       ██████╗ ██╗███████╗██████╗ ██╗      █████╗ ██╗   ██╗{RESET}",
            f"{CYAN}{BOLD}  ██║   ██║██╔════╝██╔══██╗      ██╔══██╗██║██╔════╝██╔══██╗██║     ██╔══██╗╚██╗ ██╔╝{RESET}",
            f"{BLUE}{BOLD}  ██║   ██║███████╗██████╔╝█████╗██║  ██║██║███████╗██████╔╝██║     ███████║ ╚████╔╝ {RESET}",
            f"{BLUE}{BOLD}  ██║   ██║╚════██║██╔══██╗╚════╝██║  ██║██║╚════██║██╔═══╝ ██║     ██╔══██║  ╚██╔╝  {RESET}",
            f"{BLUE}{BOLD}  ╚██████╔╝███████║██████╔╝      ██████╔╝██║███████║██║     ███████╗██║  ██║   ██║   {RESET}",
            f"{SLATE}   ╚═════╝ ╚══════╝╚═════╝       ╚═════╝ ╚═╝╚══════╝╚═╝     ╚══════╝╚═╝  ╚═╝   ╚═╝   {RESET}",
        ]
        if cols < 92:
            banner = [
                f"{CYAN}{BOLD}  ◆ USB-Display{RESET}  {SLATE}Ubuntu GNOME Wayland → {st.device_name}{RESET}"
            ]

        sub_left = f"{WHITE}{BOLD}USB-Display{RESET} {SLATE}• GNOME Wayland Virtual Monitor (USB Debugging){RESET}"
        sub_right = f"{SLATE}Uptime {WHITE}{uptime}{RESET}"
        gap = max(2, content_w - _visible_len(sub_left) - _visible_len(sub_right))
        subtitle_line = sub_left + (" " * gap) + sub_right

        adb_badge = f"{GREEN}● Ready{RESET}" if st.adb_tunnel else f"{YELLOW}○ Waiting{RESET}"
        awake_badge = f"{GREEN}● Active{RESET}" if st.stay_awake else f"{SLATE}○ Off{RESET}"
        mon_badge = f"{GREEN}● Active ({st.monitor_name}){RESET}" if st.monitor_active else f"{YELLOW}○ Starting...{RESET}"
        client_badge = (
            f"{GREEN}● Live ({st.client_ip}){RESET}"
            if st.client_connected
            else f"{YELLOW}○ Waiting for Chrome...{RESET}"
        )

        device_rows = [
            f"{SLATE}Device     {RESET}{WHITE}{BOLD}{st.device_name}{RESET}",
            f"{SLATE}Resolution {RESET}{WHITE}{st.resolution}{RESET} {SLATE}(auto-matched){RESET}",
            f"{SLATE}USB Tunnel {RESET}{adb_badge} {SLATE}(tcp:{st.port}){RESET}",
            f"{SLATE}Keep Awake {RESET}{awake_badge}",
            f"{SLATE}URL        {RESET}{CYAN}http://localhost:{st.port}{RESET}",
            f"{SLATE}Input      {RESET}{SLATE}View-only (no mic/touch){RESET}",
        ]
        audio_badge = (
            f"{GREEN}● On{RESET} {SLATE}(Opus 48kHz → {st.device_name}){RESET}"
            if st.audio_enabled
            else f"{SLATE}○ Off{RESET}"
        )
        stream_rows = [
            f"{SLATE}Display    {RESET}{mon_badge}",
            f"{SLATE}Cursor     {RESET}{GREEN}● Embedded{RESET} {SLATE}(RecordMonitor){RESET}",
            f"{SLATE}Encoder    {RESET}{WHITE}{st.encoder_label}{RESET}",
            f"{SLATE}Audio Out  {RESET}{audio_badge}",
            f"{SLATE}Target     {RESET}{WHITE}{st.fps_target} fps · {st.bitrate_kbps} kbps{RESET}",
            f"{SLATE}Viewer     {RESET}{client_badge}",
        ]

        cards: list[str] = []
        if content_w >= 88:
            col_w = (content_w - 2) // 2
            right_w = content_w - 2 - col_w
            left_box = self._box("DEVICE & USB", device_rows, col_w, CYAN)
            right_box = self._box("DISPLAY & STREAM", stream_rows, right_w, BLUE)
            for l_line, r_line in zip(left_box, right_box):
                cards.append(f"{l_line}  {r_line}")
        else:
            cards.extend(self._box("DEVICE & USB", device_rows, content_w, CYAN))
            cards.extend(self._box("DISPLAY & STREAM", stream_rows, content_w, BLUE))

        fps_color = GREEN if st.live_fps >= 20 else (YELLOW if st.live_fps > 0 else SLATE)
        metrics_line = (
            f"{SLATE}Live FPS:{RESET} {fps_color}{BOLD}{st.live_fps:5.1f} fps{RESET}   "
            f"{SLATE}Bitrate:{RESET} {WHITE}{st.throughput_mbps:5.2f} Mbps{RESET}   "
            f"{SLATE}Frames Sent:{RESET} {WHITE}{st.frames_sent:,}{RESET}   "
            f"{SLATE}Mode:{RESET} {CYAN}USB-Only (127.0.0.1){RESET}"
        )
        metrics_box = self._box("TELEMETRY", [metrics_line], content_w, SLATE)
        one_time_box: list[str] = []
        if st.launch_url:
            one_time_box = self._box("ONE-TIME URL", [f"{CYAN}{st.launch_url}{RESET}"], content_w, YELLOW)

        used_rows = len(banner) + 2 + len(cards) + len(metrics_box) + len(one_time_box) + 5
        avail_events = max(2, min(7, rows - used_rows))
        ev_list = list(st.events)[-avail_events:]
        while len(ev_list) < avail_events:
            ev_list.append("")
        events_box = self._box("ACTIVITY LOG", ev_list, content_w, SLATE)

        footer = (
            f"{BG_BAR} {WHITE}{BOLD}[A]{RESET}{BG_BAR} Toggle Audio  "
            f"{WHITE}{BOLD}[O]{RESET}{BG_BAR} Open Browser  "
            f"{WHITE}{BOLD}[K]{RESET}{BG_BAR} Keyframe  "
            f"{WHITE}{BOLD}[Q / Ctrl+C]{RESET}{BG_BAR} Stop & Remove Monitor {RESET}"
        )
        footer_line = _pad_ansi(footer, content_w)

        screen_lines = [
            *banner,
            "",
            subtitle_line,
            *cards,
            *metrics_box,
            *one_time_box,
            *events_box,
            footer_line,
        ]

        top_pad = max(0, (rows - len(screen_lines)) // 2)
        out_buf = ["\x1b[H\x1b[2J"]
        out_buf.extend("\n" for _ in range(top_pad))
        for line in screen_lines[:rows]:
            out_buf.append(f"{left_pad}{line}\n")

        sys.stdout.write("".join(out_buf))
        sys.stdout.flush()
