# George's Camera

**Your camera should be yours to look through — no account, no cloud, and no browser tab between you and the sensor.**

George's Camera is a small Linux desktop app for any USB camera the kernel can see — a webcam, a microscope, a capture dongle. It shows the live picture, takes photos, records video (with optional microphone audio), and keeps what you make in one small library. Everything stays on your own machine.

**Website:** [https://georges-camera.nodejavascript.com](https://georges-camera.nodejavascript.com) — the screenshots, the download and the install steps, on a page with no JavaScript.

## Download

**Ubuntu / Debian:** **[⬇ Download georges-camera_1.0.1_all.deb](https://github.com/nodejavascript/georges-camera/releases/latest/download/georges-camera_1.0.1_all.deb)** — save it to your Downloads folder, then install it:

```bash
cp ~/Downloads/georges-camera_1.0.1_all.deb /tmp/
sudo apt install /tmp/georges-camera_1.0.1_all.deb
```

Every version, and the source zip, is on the **[Releases page](https://github.com/nodejavascript/georges-camera/releases)**. No .deb? You can install from source instead — see [Install](#install).

## What it does

- **Live view** of any V4L2 camera, with a camera dropdown. A camera you plug in is picked up within a couple of seconds and the view switches to it.
- **Take Photo** (`Space`) — writes a JPEG at the camera's best mode (up to 1920×1080).
- **Record** (`R`) — records the live stream to an H.264 MP4.
- **Record audio** — pick a microphone from the dropdown and tick the checkbox. The checkbox is live: tick it mid-recording and audio starts from that moment; untick and it goes quiet again.
- **Library** (`L`) — thumbnail grid or list view (your choice is remembered). Newest first, with the date, file size and — for videos — the length. Single-click selects, Shift-click selects a range, Ctrl-click toggles items, double-click opens. Right-click for Open, Show in Files, Rename, Move To, Copy To, Star, Move to Trash, Delete Permanently and Properties — single or several at once.
- **Fullscreen** (`F11`).
- **Opening media stays normal**: videos open in your default video app, photos open in your default image app.

## Screenshots

The library in thumbnail view:

![George's Camera — library thumbnail view](docs/screenshot-library-thumbnails.png)

The same library in list view, with date, size, type and video length:

![George's Camera — library list view](docs/screenshot-library-list.png)

Right-clicking an item in the list opens the action menu — **Open**, **Show in Files**, **Rename…**, **Move To…**, **Copy To…**, **Star** / **Unstar**, **Move to Trash**, **Delete Permanently…** and **Properties**. Select several first (Shift-click a range, Ctrl-click to toggle) and the menu changes to the actions that apply to all of them: **Move To…**, **Copy To…**, **Star**, **Move to Trash** and **Delete Permanently…**.

The files in these screenshots are generated test patterns, not real camera photos.

## Dependencies (what the app needs to work)

George's Camera needs two things:

- **Python 3 with GTK 4 bindings** (PyGObject)
- **ffmpeg**

Audio recording additionally uses the PulseAudio/PipeWire tools (`pactl`, `arecord`), which a normal Linux desktop already has.

The **.deb** lets `apt` install them for you if they are missing. The **install.sh** script installs only George's Camera and none of these — they are listed here for reference, in case the app starts and something is missing:

| Distro | For reference only |
|---|---|
| Debian / Ubuntu | `sudo apt install python3-gi gir1.2-gtk-4.0 ffmpeg` |
| Fedora | `sudo dnf install python3-gobject gtk4 ffmpeg` |
| Arch | `sudo pacman -S python-gobject gtk4 ffmpeg` |

## Install

### From the .deb (Ubuntu, Debian and their derivatives)

Download [georges-camera_1.0.1_all.deb](https://github.com/nodejavascript/georges-camera/releases/latest/download/georges-camera_1.0.1_all.deb) — or pick a version on the [Releases](https://github.com/nodejavascript/georges-camera/releases/latest) page — then install it with:

```bash
cp ~/Downloads/georges-camera_1.0.1_all.deb /tmp/
sudo apt install /tmp/georges-camera_1.0.1_all.deb
```

`apt` will install the two things the app needs to run (Python 3 with GTK 4, and ffmpeg) if your machine does not already have them — you do not need to install those yourself.

The copy into `/tmp` is only there to keep the install silent: apt's sandboxed helper cannot read files inside a private home folder, so installing straight from `~/Downloads` makes apt print a harmless *`Notice: Download is performed unsandboxed as root…`* line. Installing from `/tmp` avoids it. (apt may still print one *`Note, selecting 'georges-camera' instead of …`* line — that is normal for any local `.deb` file.) The install finished when you see `Setting up georges-camera`.

The package puts the app in `/usr/lib/georges-camera/`, the **George's Camera** menu entry and icon in the system folders, and the `georges-camera` command in `/usr/bin`. Remove the app later with `sudo apt remove georges-camera`.

### From source (any Linux distribution, no sudo needed)

```bash
git clone https://github.com/nodejavascript/georges-camera.git
cd georges-camera
./install.sh
```

The installer only installs George's Camera: the app goes into `~/.local/share/georges-camera/`, the **George's Camera** entry into your applications menu, the icon, and the `georges-camera` command into `~/.local/bin`. It installs nothing else.

### Manual install

If you would rather not run the script, the same steps by hand:

```bash
# 1. the app
mkdir -p ~/.local/share/georges-camera
install -m 755 georges_camera.py ~/.local/share/georges-camera/georges_camera.py

# 2. the icon
mkdir -p ~/.local/share/icons/hicolor/256x256/apps
install -m 644 georges-camera.png ~/.local/share/icons/hicolor/256x256/apps/georges-camera.png

# 3. the menu entry
sed "s|@APP_PATH@|$HOME/.local/share/georges-camera/georges_camera.py|g" \
  georges-camera.desktop.in > ~/.local/share/applications/io.github.nodejavascript.GeorgesCamera.desktop

# 4. command
mkdir -p ~/.local/bin
ln -sf ~/.local/share/georges-camera/georges_camera.py ~/.local/bin/georges-camera
```

## Run

Open **George's Camera** from your applications menu (Super, type "George's Camera"), or run `georges-camera` (or `python3 ~/.local/share/georges-camera/georges_camera.py`).

`python3 georges_camera.py --list` prints the cameras it can see.

## Where your files go

| What | Where |
|---|---|
| Photos and recordings | `~/Pictures/Camera/camera-YYYYMMDD-HHMMSS.jpg` / `.mp4` |
| Settings (last camera, microphone, starred items, library view) | `~/.config/camera-app.json` |
| Thumbnail and length cache | `~/.cache/camera-app/` |

## Uninstall

If you installed the .deb:

```bash
sudo apt remove georges-camera
```

If you installed with `./install.sh`:

```bash
rm -rf ~/.local/share/georges-camera
rm -f  ~/.local/share/applications/io.github.nodejavascript.GeorgesCamera.desktop
rm -f  ~/.local/share/icons/hicolor/256x256/apps/georges-camera.png
rm -f  ~/.local/bin/georges-camera
```

Your photos and videos in `~/Pictures/Camera` are left alone.

## How it works

The camera is read by `ffmpeg` over V4L2 (MJPEG passed through untouched when the camera offers it). The newest JPEG frame is kept in memory for the live view, the same frame stream becomes the H.264 recording, and the microphone is captured through PulseAudio/PipeWire. When a recording that used audio stops, the audio is muxed into the MP4. The interface is pure GTK 4 via PyGObject. Nothing is uploaded anywhere; there is no network code in the app.

## Licence

MIT — see [LICENSE](LICENSE).
