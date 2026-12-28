# USB-Display

Turn any Android phone or tablet into an extended second monitor on **Ubuntu (GNOME, Wayland)** using just a USB cable and Chrome — **no dummy HDMI plug, no Wi-Fi, and no Android app required**.

![USB-Display CLI](assets/cli-screenshot.png)

## Quick Start (Download & Run)

### 1. Download
Download the latest release archive from the [**Releases**](https://github.com/arko252007-dot/USB-Display/releases) page and extract it:

```bash
tar -xzf USB-Display-v*.tar.gz
cd USB-Display-*
./install.sh
```

<details>
<summary>Or install from source with Git</summary>

```bash
git clone https://github.com/arko252007-dot/USB-Display.git
cd USB-Display
./install.sh
```
</details>

<details>
<summary>Upgrading from an earlier version (e.g. v1.0.0)</summary>

If you installed from Git:
```bash
cd USB-Display
git pull
```

If you downloaded a release tarball, extract the new archive and run `./install.sh --no-apt` so `~/.local/bin/USB-Display` updates to the new release folder.
</details>

### 2. Enable USB Debugging on Your Android Device
1. Open **Settings → About device** and tap **Build number** 7 times.
2. Open **Settings → System → Developer options** and turn on **USB debugging**.
3. Plug your device into your Ubuntu PC via USB and tap **Allow** on the *"Allow USB debugging?"* popup.
4. Make sure **Chrome** (or another Chromium browser) is installed on the device.

### 3. Run
```bash
USB-Display
```

That's it! It automatically detects your device's screen size, creates the extended virtual monitor in **Settings → Displays**, launches Chrome in fullscreen, keeps the screen awake, and cleans up everything (and closes the browser tab back to the Home screen) when you exit.

---

## Controls

| Key | Action |
| --- | --- |
| **`A`** | Toggle desktop playback audio to your device *(no microphone is used)* |
| **`O`** | Re-open the display stream on your device |
| **`K`** | Force an instant video keyframe refresh |
| **`Q`** or **`Ctrl+C`** | Stop streaming, close the browser tab, return device to Home, and remove the virtual monitor |

## Features
- **Zero Android App:** Streams to an isolated Chrome Custom Tab over `adb reverse` (no leftover tabs when you quit).
- **Hardware Accelerated:** Automatically uses AMD/Intel VA-API or NVIDIA NVENC when available, with `x264` / `openh264` software fallback.
- **Auto-Matched Resolution:** Reads your device's physical screen size automatically (`--resolution` overrides it).
- **USB-Only Security:** Listens strictly on `127.0.0.1` over USB — nothing is exposed over Wi-Fi.
- **Optional Playback Audio:** Routes desktop sound through a temporary PipeWire virtual sink without touching any microphone or triggering GNOME's mic indicator.

## CLI Options

| Flag | Default | Description |
| --- | --- | --- |
| `--resolution` | `auto` | Set resolution manually (`WxH`, e.g. `1920x1080`) or `auto` |
| `--fps` | `30` | Target framerate |
| `--bitrate` | `4000` | Video bitrate in kbps |
| `--encoder` | `auto` | `auto`, `vaapi`, `nvenc`, or `x264` |
| `--audio` | `false` | Start with desktop audio streaming enabled |
| `--serial` | `none` | Device serial when multiple Android devices are plugged in |
| `--port` | `8443` | Local TCP port for `adb reverse` |
| `--no-open` | `false` | Do not auto-open Chrome on the device |
| `--no-tui` | `false` | Print plain terminal logs instead of the full-screen CLI |

## Requirements
- **PC:** Ubuntu 24.04 / 26.04 LTS running **GNOME on Wayland** (PipeWire + WirePlumber).
- **Device:** Android with USB Debugging enabled and Chrome (or Brave / Edge / Samsung Internet).

## Troubleshooting
- **"Unsupported session type 'x11'"**: Select **Ubuntu (Wayland)** at the login screen.
- **"ADB device unauthorized"**: Unlock your device and tap **Allow** on the USB debugging prompt.
- **Multiple devices plugged in**: Run `adb devices` and pass `--serial <SERIAL>`.

## Contributing & Forks
Contributions and forks (e.g., KDE/wlroots backends or new clients) are welcome! See [CONTRIBUTING.md](CONTRIBUTING.md) for architecture, wire protocol specs, and dev checks, and [CHANGELOG.md](CHANGELOG.md) for release notes.

## License
MIT — see [LICENSE](LICENSE).
