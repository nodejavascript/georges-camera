#!/usr/bin/env python3
"""George's Camera — a native GTK4 viewer for any USB / V4L2 camera.

Lists whatever cameras the kernel sees in a dropdown (auto-switching when a
new camera is plugged in), shows the live view, saves photos on Take Photo
(or Space), and records video on Record (or R) — with the microphone when
"Record audio" is ticked and an audio input is available.

Photos and recordings are saved to ~/Pictures/Camera/.
"""
from __future__ import annotations

import collections
import datetime as dt
import glob
import json
import os
import queue
import re
import shutil
import signal
import struct
import subprocess
import sys
import threading
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Pango", "1.0")
from gi.repository import Gdk, GLib, Gtk, Pango

HOME = os.path.expanduser("~")
PHOTO_DIR = os.path.join(HOME, "Pictures", "Camera")
CONFIG = os.path.join(HOME, ".config", "camera-app.json")
REPO_URL = "https://github.com/nodejavascript/georges-camera"
THUMB_DIR = os.path.join(HOME, ".cache", "camera-app", "thumbs")
MEDIA_EXT = {".jpg", ".jpeg", ".png", ".mp4", ".mkv", ".mov"}
VIDEO_EXT = {".mp4", ".mkv", ".mov"}
CONFIGS = [(1920, 1080), (1280, 720), (640, 480), (0, 0)]

_lock = threading.Lock()
_latest: bytes | None = None
_frame_id = 0
_gen = 0
_device: str | None = None
_proc: subprocess.Popen | None = None
_fps = 0.0
_fps_times: collections.deque = collections.deque(maxlen=240)
_recording_flag = False
_audio_on = False
_record_queue: "queue.Queue[bytes | None]" = queue.Queue(maxsize=64)


def list_media() -> list[dict]:
    """All photos and videos in the Camera folder, newest first."""
    try:
        names = os.listdir(PHOTO_DIR)
    except OSError:
        return []
    out: list[dict] = []
    for name in names:
        ext = os.path.splitext(name)[1].lower()
        if ext not in MEDIA_EXT:
            continue
        path = os.path.join(PHOTO_DIR, name)
        if not os.path.isfile(path):
            continue
        try:
            st = os.stat(path)
        except OSError:
            continue
        out.append({
            "path": path, "name": name, "ext": ext,
            "mtime": st.st_mtime, "size": st.st_size, "video": ext in VIDEO_EXT,
        })
    out.sort(key=lambda d: d["mtime"], reverse=True)
    return out


def _thumb_path(path: str) -> str:
    return os.path.join(THUMB_DIR, os.path.basename(path) + ".jpg")


def video_thumb(path: str) -> str | None:
    """320x180 JPEG thumbnail for a video, cached in ~/.cache/camera-app/thumbs."""
    thumb = _thumb_path(path)
    try:
        if os.path.exists(thumb) and os.path.getmtime(thumb) >= os.path.getmtime(path):
            return thumb
        os.makedirs(THUMB_DIR, exist_ok=True)
    except OSError:
        return None
    for extra in (["-ss", "0.5"], []):
        try:
            r = subprocess.run(
                ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *extra, "-i", path,
                 "-frames:v", "1",
                 "-vf", "scale=320:180:force_original_aspect_ratio=increase,crop=320:180",
                 thumb],
                capture_output=True, timeout=15,
            )
            if r.returncode == 0 and os.path.exists(thumb) and os.path.getsize(thumb) > 0:
                return thumb
        except Exception:
            pass
    return None


def photo_thumb(path: str) -> str | None:
    """320x180 JPEG thumbnail for a photo, cached in ~/.cache/camera-app/thumbs."""
    thumb = _thumb_path(path)
    try:
        if os.path.exists(thumb) and os.path.getmtime(thumb) >= os.path.getmtime(path):
            return thumb
        os.makedirs(THUMB_DIR, exist_ok=True)
    except OSError:
        return None
    try:
        from PIL import Image

        im = Image.open(path).convert("RGB")
        w, h = im.size
        scale = max(320 / w, 180 / h)
        im = im.resize((max(320, round(w * scale)), max(180, round(h * scale))))
        left = (im.width - 320) // 2
        top = (im.height - 180) // 2
        im.crop((left, top, left + 320, top + 180)).save(thumb, "JPEG", quality=85)
        return thumb
    except Exception:
        return None


def list_cameras() -> list[dict]:
    """All V4L2 capture devices, by stable by-id key when one exists."""
    cams: list[dict] = []
    seen: set[str] = set()

    def add(key: str, path: str) -> None:
        if path in seen or not os.path.exists(path):
            return
        seen.add(path)
        node = os.path.basename(path)
        raw = ""
        try:
            with open(f"/sys/class/video4linux/{node}/name") as fh:
                raw = fh.read().strip()
        except OSError:
            pass
        label = raw.split(":")[0].strip() or node
        cams.append({"key": key, "label": label, "path": path})

    for link in sorted(glob.glob("/dev/v4l/by-id/*-video-index0")):
        add(os.path.basename(link), os.path.realpath(link))

    for path in sorted(glob.glob("/dev/video*")):
        node = os.path.basename(path)
        try:
            with open(f"/sys/class/video4linux/{node}/index") as fh:
                if fh.read().strip() != "0":
                    continue
        except OSError:
            pass
        add(path, path)

    counts: dict[str, int] = {}
    for cam in cams:
        counts[cam["label"]] = counts.get(cam["label"], 0) + 1
    for cam in cams:
        if counts[cam["label"]] > 1:
            cam["label"] += f" ({os.path.basename(cam['path'])})"
    return cams


def list_audio_sources() -> list[dict]:
    """Microphone inputs (PipeWire/Pulse sources) as {name, label, args}."""
    out: list[dict] = []
    try:
        r = subprocess.run(
            ["pactl", "list", "sources"], capture_output=True, text=True, timeout=3
        )
        if r.returncode == 0:
            for block in r.stdout.split("Source #")[1:]:
                name = desc = None
                for line in block.splitlines():
                    s = line.strip()
                    if s.startswith("Name:"):
                        name = s.split(":", 1)[1].strip()
                    elif s.startswith("Description:"):
                        desc = s.split(":", 1)[1].strip()
                if name and not name.endswith(".monitor"):
                    out.append({
                        "name": name,
                        "label": desc or name,
                        "args": ["-f", "pulse", "-i", name],
                    })
            if out:
                return out
    except Exception:
        pass
    try:
        r = subprocess.run(["arecord", "-l"], capture_output=True, text=True, timeout=3)
        for line in r.stdout.splitlines():
            m = re.match(r"card (\d+):.*device (\d+):", line)
            if m:
                dev = f"plughw:{m.group(1)},{m.group(2)}"
                out.append({"name": dev, "label": line.strip(), "args": ["-f", "alsa", "-i", dev]})
    except Exception:
        pass
    return out


def default_audio_source() -> str | None:
    try:
        r = subprocess.run(
            ["pactl", "get-default-source"], capture_output=True, text=True, timeout=3
        )
        if r.returncode == 0:
            return r.stdout.strip() or None
    except Exception:
        pass
    return None


def fmt_size(n: int) -> str:
    if n >= 1_000_000_000:
        return f"{n / 1_000_000_000:.1f} GB"
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f} MB"
    if n >= 1_000:
        return f"{n / 1_000:.0f} KB"
    return f"{n} B"


DUR_CACHE = os.path.join(HOME, ".cache", "camera-app", "durations.json")
_dur_cache: dict | None = None


def probe_duration(path: str) -> float | None:
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", path],
            capture_output=True, text=True, timeout=10,
        )
        if r.returncode == 0 and r.stdout.strip():
            return float(r.stdout.strip().splitlines()[0])
    except Exception:
        pass
    return None


def video_duration(it: dict) -> float | None:
    """Duration in seconds, cached by name+mtime in ~/.cache/camera-app/durations.json."""
    global _dur_cache
    if _dur_cache is None:
        try:
            with open(DUR_CACHE) as fh:
                _dur_cache = json.load(fh)
        except Exception:
            _dur_cache = {}
    ent = _dur_cache.get(it["name"])
    if isinstance(ent, dict) and ent.get("mtime") == it["mtime"]:
        return ent.get("duration")
    dur = probe_duration(it["path"])
    _dur_cache[it["name"]] = {"mtime": it["mtime"], "duration": dur}
    try:
        os.makedirs(os.path.dirname(DUR_CACHE), exist_ok=True)
        with open(DUR_CACHE, "w") as fh:
            json.dump(_dur_cache, fh)
    except Exception:
        pass
    return dur


def fmt_duration(dur: float | None) -> str:
    if dur is None:
        return ""
    secs = int(round(dur))
    return f"{secs // 60}:{secs % 60:02d}"


def load_config() -> dict:
    try:
        with open(CONFIG) as fh:
            data = json.load(fh)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_config(cfg: dict) -> None:
    try:
        os.makedirs(os.path.dirname(CONFIG), exist_ok=True)
        with open(CONFIG, "w") as fh:
            json.dump(cfg, fh)
    except Exception:
        pass


def load_last_key() -> str | None:
    return load_config().get("last_camera")


def save_last_key(key: str) -> None:
    cfg = load_config()
    cfg["last_camera"] = key
    save_config(cfg)


def build_cmd(device: str, w: int, h: int) -> list[str]:
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-f", "v4l2"]
    if w:
        cmd += ["-input_format", "mjpeg", "-video_size", f"{w}x{h}", "-framerate", "30"]
        return cmd + ["-i", device, "-c:v", "copy", "-f", "mjpeg", "pipe:1"]
    return cmd + ["-i", device, "-f", "mjpeg", "-q:v", "4", "pipe:1"]


def jpeg_dims(frame: bytes) -> tuple[int, int]:
    head = frame[:2000]
    i = head.find(b"\xff\xc0", 2)
    if i < 0:
        i = head.find(b"\xff\xc2", 2)
    if i < 0:
        return (0, 0)
    return ((frame[i + 7] << 8) | frame[i + 8], (frame[i + 5] << 8) | frame[i + 6])


def request_device(path: str | None) -> None:
    """Switch the capture worker to another device (None = stop)."""
    global _device, _latest, _gen, _fps
    with _lock:
        _device = path
        _latest = None
        _gen += 1
        _fps = 0.0
        _fps_times.clear()
        proc = _proc
    if proc is not None:
        try:
            proc.kill()
        except Exception:
            pass


def capture_worker() -> None:
    """Run ffmpeg on the requested device and keep the newest JPEG in memory."""
    global _latest, _frame_id, _proc, _fps
    while True:
        with _lock:
            dev = _device
        if not dev:
            time.sleep(0.2)
            continue
        dev_streamed = False
        for w, h in CONFIGS:
            with _lock:
                if _device != dev:
                    break
            proc = subprocess.Popen(
                build_cmd(dev, w, h), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
            )
            with _lock:
                _proc = proc
                gen = _gen
            frames = 0
            buf = b""
            stop_stream = False
            try:
                while not stop_stream:
                    chunk = proc.stdout.read(65536)
                    if not chunk:
                        break
                    buf += chunk
                    while True:
                        s = buf.find(b"\xff\xd8")
                        if s < 0:
                            buf = b""
                            break
                        e = buf.find(b"\xff\xd9", s + 2)
                        if e < 0:
                            if s:
                                buf = buf[s:]
                            break
                        frame = buf[s:e + 2]
                        buf = buf[e + 2:]
                        with _lock:
                            if _gen != gen:
                                stale = True
                            else:
                                stale = False
                                _latest = frame
                                _frame_id += 1
                        if stale:
                            stop_stream = True
                            break
                        frames += 1
                        now = time.monotonic()
                        _fps_times.append(now)
                        while _fps_times and now - _fps_times[0] > 2.0:
                            _fps_times.popleft()
                        if len(_fps_times) > 1:
                            _fps = (len(_fps_times) - 1) / (now - _fps_times[0])
                        if _recording_flag:
                            try:
                                _record_queue.put_nowait(frame)
                            except queue.Full:
                                pass
                        if frames == 1:
                            fw, fh = jpeg_dims(frame)
                            desc = f"{fw}x{fh}" if fw else (f"{w}x{h}" if w else "auto")
                            print(f"streaming {dev} {desc}", flush=True)
            finally:
                try:
                    proc.kill()
                    proc.wait(timeout=2)
                except Exception:
                    pass
                with _lock:
                    if _proc is proc:
                        _proc = None
            with _lock:
                changed = _device != dev or _gen != gen
            if changed:
                break
            if frames:
                dev_streamed = True
                time.sleep(0.3)
                break
        if not dev_streamed:
            time.sleep(1.0)


class CameraApp(Gtk.Application):
    def __init__(self) -> None:
        super().__init__(application_id="io.github.nodejavascript.GeorgesCamera")
        self.win = None
        self._last_shown = 0
        self._live_set = False
        self._live_text = ""
        v = load_config().get("library_view")
        self._lib_view = v if v in ("thumb", "list") else "thumb"
        self._cams: list[dict] = []
        self._known_keys: set[str] = set()
        self._current_key: str | None = None
        self._syncing = False
        self._rec: dict | None = None
        self._audio_sources = list_audio_sources()
        self._audio_auto = True
        self._audio_syncing = False
        self._starred: set[str] = set(load_config().get("starred", []))
        self._selection: set[str] = set()
        self._anchor: str | None = None
        self._items: list[dict] = []
        self._tile_widgets: dict = {}

    def do_activate(self) -> None:
        if self.win is not None:
            self.win.present()
            return

        win = Gtk.ApplicationWindow(application=self)
        win.set_title("George's Camera")
        win.set_default_size(1280, 820)
        self.win = win

        css = Gtk.CssProvider()
        css.load_from_data(
            ".cam-item { padding: 6px; border-radius: 8px; }"
            ".cam-item:hover { background-color: rgba(255,255,255,0.07); }"
            ".cam-item.selected { background-color: rgba(47,125,216,0.32); }"
        )
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), css,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )

        top = Gtk.Box(spacing=8)
        for side in ("top", "bottom"):
            getattr(top, f"set_margin_{side}")(6)
        for side in ("start", "end"):
            getattr(top, f"set_margin_{side}")(8)

        snap_btn = Gtk.Button(label="Take Photo")
        snap_btn.add_css_class("suggested-action")
        snap_btn.connect("clicked", self.on_snap)

        self.record_btn = Gtk.Button(label="Record")
        self.record_btn.connect("clicked", self.on_record)

        fs_btn = Gtk.Button(label="Fullscreen")
        fs_btn.connect("clicked", self.on_fullscreen)

        self.lib_btn = Gtk.Button(label="Library")
        self.lib_btn.connect("clicked", self.on_library)

        self.view_btn = Gtk.Button(label="List view")
        self.view_btn.connect("clicked", self.on_toggle_view)
        self._update_view_btn_label()
        self.view_btn.set_visible(False)

        self.cam_dd = Gtk.DropDown.new_from_strings([""])
        self.cam_dd.set_size_request(190, -1)
        self.cam_dd.connect("notify::selected", self._on_cam_selected)

        self.audio_chk = Gtk.CheckButton(label="Record audio")
        self.audio_chk.connect("toggled", self._on_audio_toggled)
        audio_labels = [s["label"] for s in self._audio_sources]
        self.audio_dd = Gtk.DropDown.new_from_strings(audio_labels or ["no microphone"])
        self.audio_dd.set_size_request(160, -1)
        self.audio_dd.connect("notify::selected", self._on_audio_selected)
        if not self._audio_sources:
            self.audio_chk.set_label("Record audio (no mic)")
            self.audio_chk.set_sensitive(False)
            self.audio_dd.set_sensitive(False)
            self.audio_chk.set_tooltip_text("No audio input device was found")
        else:
            print("audio sources:", audio_labels, flush=True)

        self.status = Gtk.Label(label="starting…")
        self.status.set_hexpand(True)
        self.status.set_halign(Gtk.Align.END)
        self.status.set_ellipsize(Pango.EllipsizeMode.END)

        top.append(snap_btn)
        top.append(self.record_btn)
        top.append(self.audio_chk)
        top.append(self.audio_dd)
        top.append(fs_btn)
        top.append(self.cam_dd)
        top.append(self.lib_btn)
        top.append(self.view_btn)
        top.append(self.status)

        self.picture = Gtk.Picture()
        self.picture.set_hexpand(True)
        self.picture.set_vexpand(True)
        self.picture.set_can_shrink(True)
        self.picture.set_content_fit(Gtk.ContentFit.CONTAIN)

        self.lib_scroll = Gtk.ScrolledWindow()
        self.lib_scroll.set_hexpand(True)
        self.lib_scroll.set_vexpand(True)

        self.stack = Gtk.Stack()
        self.stack.set_hexpand(True)
        self.stack.set_vexpand(True)
        self.stack.add_named(self.picture, "live")
        self.stack.add_named(self.lib_scroll, "library")

        footer = Gtk.Box(spacing=6)
        footer.set_halign(Gtk.Align.CENTER)
        footer.set_margin_bottom(4)
        footer_link = Gtk.LinkButton(
            uri=REPO_URL,
            label="George's Camera on GitHub \u2014 open source",
        )
        footer_link.add_css_class("caption")
        footer.append(footer_link)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        root.append(top)
        root.append(self.stack)
        root.append(footer)
        win.set_child(root)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self.on_key)
        win.add_controller(keys)
        win.connect("close-request", self._on_close)

        threading.Thread(target=capture_worker, daemon=True).start()
        self._refresh_cameras(initial=True)
        GLib.timeout_add_seconds(2, self._rescan_timer)
        GLib.timeout_add(33, self._tick)
        win.present()

    def _initial_index(self, cams: list[dict]) -> int:
        keys = [c["key"] for c in cams]
        last = load_last_key()
        if last in keys:
            return keys.index(last)
        # default to the most recently enumerated device (highest /dev/videoN)
        best, best_n = 0, -1
        for i, cam in enumerate(cams):
            m = re.search(r"(\d+)$", cam["path"])
            n = int(m.group(1)) if m else -1
            if n > best_n:
                best, best_n = i, n
        return best

    def _refresh_cameras(self, initial: bool = False) -> None:
        cams = list_cameras()
        keys = [c["key"] for c in cams]
        if not initial and keys == [c["key"] for c in self._cams]:
            return
        new_keys = set(keys) - self._known_keys
        self._cams = cams
        self._known_keys = set(keys)
        self._syncing = True
        labels = [c["label"] for c in cams]
        self.cam_dd.set_model(Gtk.StringList.new(labels or ["no camera found"]))
        sel = -1
        if cams:
            if initial:
                sel = self._initial_index(cams)
            elif new_keys:
                sel = next(i for i, c in enumerate(cams) if c["key"] in new_keys)
            elif self._current_key in keys:
                sel = keys.index(self._current_key)
            else:
                sel = self._initial_index(cams)
        if sel >= 0:
            self.cam_dd.set_selected(sel)
            self._apply_selection(cams[sel])
        self._syncing = False

    def _rescan_timer(self) -> bool:
        try:
            self._refresh_cameras()
        except Exception as exc:  # noqa: BLE001
            print("camera scan failed:", exc, flush=True)
        return True

    def _on_cam_selected(self, dd, _pspec) -> None:
        if self._syncing:
            return
        idx = dd.get_selected()
        if 0 <= idx < len(self._cams):
            self._apply_selection(self._cams[idx])

    def _apply_selection(self, cam: dict) -> None:
        if self._rec is not None:
            self._stop_recording()
        self._current_key = cam["key"]
        request_device(cam["path"])
        save_last_key(cam["key"])
        self._live_set = False
        self._last_shown = 0
        if self.stack.get_visible_child_name() == "live":
            self.status.set_text(f"connecting to {cam['label']}…")
        print(f"camera -> {cam['label']} ({cam['path']})", flush=True)
        if self._audio_auto:
            self._pick_audio_for_cam(cam)

    def _on_audio_selected(self, dd, _pspec) -> None:
        if self._audio_syncing:
            return
        self._audio_auto = False
        self._update_audio_tooltip()

    def _on_audio_toggled(self, chk) -> None:
        """The checkbox is live: it takes effect even mid-recording."""
        global _audio_on
        _audio_on = chk.get_active()
        rec = self._rec
        if rec is not None and _audio_on and rec.get("wav"):
            rec["audio_used"] = True
        print("record audio ->", "on" if _audio_on else "off", flush=True)

    def _update_audio_tooltip(self) -> None:
        idx = self.audio_dd.get_selected()
        if 0 <= idx < len(self._audio_sources):
            self.audio_chk.set_tooltip_text(
                "Microphone: " + self._audio_sources[idx]["label"]
            )

    def _pick_audio_for_cam(self, cam: dict) -> None:
        """Default the mic to the system default input, else the camera's own mic."""
        if not self._audio_sources:
            return
        idx = None
        dflt = default_audio_source()
        if dflt:
            for i, src in enumerate(self._audio_sources):
                if src["name"] == dflt:
                    idx = i
                    break
        if idx is None:
            usb_id = cam["key"].replace("-video-index0", "") if cam["key"].startswith("usb-") else ""
            if usb_id:
                for i, src in enumerate(self._audio_sources):
                    if usb_id in src["name"]:
                        idx = i
                        break
        if idx is None:
            idx = 0
        self._audio_syncing = True
        self.audio_dd.set_selected(idx)
        self._audio_syncing = False
        self._update_audio_tooltip()
        print("audio mic ->", self._audio_sources[idx]["label"], flush=True)

    def _tick(self) -> bool:
        with _lock:
            fid = _frame_id
            frame = _latest
        if frame is not None and fid != self._last_shown:
            try:
                texture = Gdk.Texture.new_from_bytes(GLib.Bytes.new(frame))
                self.picture.set_paintable(texture)
                self._last_shown = fid
                if not self._live_set:
                    self._live_set = True
                    self._live_text = (
                        f"live  {texture.get_width()}\u00d7{texture.get_height()}"
                    )
                    if self.stack.get_visible_child_name() == "live":
                        self.status.set_text(self._live_text)
                    print(
                        f"live {texture.get_width()}x{texture.get_height()}", flush=True
                    )
            except Exception as exc:  # noqa: BLE001
                print("frame decode failed:", exc, flush=True)
        return True

    def on_snap(self, *_args) -> None:
        with _lock:
            frame = _latest
        if frame is None:
            self.status.set_text("no frame yet")
            return
        os.makedirs(PHOTO_DIR, exist_ok=True)
        base = "camera-" + dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        path = os.path.join(PHOTO_DIR, base + ".jpg")
        n = 2
        while os.path.exists(path):
            path = os.path.join(PHOTO_DIR, f"{base}-{n}.jpg")
            n += 1
        with open(path, "wb") as fh:
            fh.write(frame)
        if self.stack.get_visible_child_name() == "live":
            self.status.set_text("Saved  " + os.path.basename(path))
            self.status.set_tooltip_text(path)
        else:
            self._build_library()
        print("snapshot", path, flush=True)

    def on_library(self, *_args) -> None:
        if self.stack.get_visible_child_name() == "library":
            self.stack.set_visible_child_name("live")
            self.lib_btn.set_label("Library")
            self.view_btn.set_visible(False)
            self.status.set_text(self._live_text or "")
        else:
            self._build_library()
            self.stack.set_visible_child_name("library")
            self.lib_btn.set_label("Back to camera")
            self.view_btn.set_visible(True)
            self.status.set_text("")
            self.status.set_tooltip_text(None)

    def on_toggle_view(self, *_args) -> None:
        self._lib_view = "list" if self._lib_view == "thumb" else "thumb"
        cfg = load_config()
        cfg["library_view"] = self._lib_view
        save_config(cfg)
        self._update_view_btn_label()
        self._build_library()
        print("library view ->", self._lib_view, flush=True)

    def _update_view_btn_label(self) -> None:
        self.view_btn.set_label(
            "List view" if self._lib_view == "thumb" else "Thumbnail view"
        )

    def _build_library(self) -> None:
        items = list_media()
        self._items = items
        self._selection = set()
        self._anchor = None
        self._tile_widgets = {}
        if self._lib_view == "list":
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            for side in ("top", "bottom", "start", "end"):
                getattr(box, f"set_margin_{side}")(10)
            if not items:
                empty = Gtk.Label(
                    label="No photos or videos yet.\nTake a photo or record a video — it will appear here."
                )
                empty.set_margin_top(60)
                box.append(empty)
            else:
                for it in items:
                    box.append(self._make_list_row(it))
            self.lib_scroll.set_child(box)
        else:
            flow = Gtk.FlowBox()
            flow.set_valign(Gtk.Align.START)
            flow.set_halign(Gtk.Align.CENTER)
            flow.set_selection_mode(Gtk.SelectionMode.NONE)
            flow.set_max_children_per_line(6)
            flow.set_min_children_per_line(1)
            flow.set_homogeneous(True)
            for side in ("top", "bottom", "start", "end"):
                getattr(flow, f"set_margin_{side}")(12)
            if not items:
                empty = Gtk.Label(
                    label="No photos or videos yet.\nTake a photo or record a video — it will appear here."
                )
                empty.set_margin_top(60)
                flow.append(empty)
            else:
                for it in items:
                    flow.append(self._make_tile(it))
            self.lib_scroll.set_child(flow)
        print(f"library: {len(items)} items ({self._lib_view})", flush=True)

    def _make_tile(self, it: dict):
        pic = Gtk.Picture()
        pic.set_size_request(320, 180)
        pic.set_can_shrink(True)
        pic.set_content_fit(Gtk.ContentFit.COVER)
        img_path = video_thumb(it["path"]) if it["video"] else photo_thumb(it["path"])
        if img_path:
            try:
                pic.set_paintable(Gdk.Texture.new_from_filename(img_path))
            except Exception as exc:  # noqa: BLE001
                print("thumbnail failed:", it["name"], exc, flush=True)
        overlay = Gtk.Overlay()
        overlay.set_child(pic)
        if it["video"]:
            play = Gtk.Label(label="\u25b6")
            play.set_halign(Gtk.Align.CENTER)
            play.set_valign(Gtk.Align.CENTER)
            play.add_css_class("title-1")
            overlay.add_overlay(play)
        if it["name"] in self._starred:
            star = Gtk.Label(label="\u2605")
            star.set_halign(Gtk.Align.END)
            star.set_valign(Gtk.Align.START)
            for side in ("top", "end"):
                getattr(star, f"set_margin_{side}")(6)
            star.add_css_class("title-2")
            overlay.add_overlay(star)
        lbl = Gtk.Label(label=it["name"])
        lbl.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        lbl.set_max_width_chars(28)
        lbl.add_css_class("caption")
        created = dt.datetime.fromtimestamp(it["mtime"]).strftime("%b %d, %Y  %H:%M")
        meta = Gtk.Label(label=f"{created}  \u00b7  {fmt_size(it['size'])}")
        meta.add_css_class("caption")
        meta.add_css_class("dim-label")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        box.append(overlay)
        box.append(lbl)
        box.append(meta)
        self._attach_tile_handlers(box, it)
        return box

    def _make_list_row(self, it: dict):
        pic = Gtk.Picture()
        pic.set_size_request(96, 54)
        pic.set_can_shrink(True)
        pic.set_content_fit(Gtk.ContentFit.COVER)
        img_path = video_thumb(it["path"]) if it["video"] else photo_thumb(it["path"])
        if img_path:
            try:
                pic.set_paintable(Gdk.Texture.new_from_filename(img_path))
            except Exception as exc:  # noqa: BLE001
                print("thumbnail failed:", it["name"], exc, flush=True)
        row = Gtk.Box(spacing=10)
        row.append(pic)
        name = Gtk.Label(label=it["name"])
        name.set_hexpand(True)
        name.set_halign(Gtk.Align.START)
        name.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        row.append(name)
        created = dt.datetime.fromtimestamp(it["mtime"]).strftime("%b %d, %Y  %H:%M")
        date = Gtk.Label(label=created)
        date.add_css_class("caption")
        date.add_css_class("dim-label")
        row.append(date)
        if it["video"]:
            length = fmt_duration(video_duration(it))
        else:
            length = ""
        dur_lbl = Gtk.Label(label=length)
        dur_lbl.add_css_class("caption")
        dur_lbl.add_css_class("dim-label")
        dur_lbl.set_size_request(56, -1)
        dur_lbl.set_xalign(1.0)
        row.append(dur_lbl)
        size = Gtk.Label(label=fmt_size(it["size"]))
        size.add_css_class("caption")
        size.add_css_class("dim-label")
        size.set_size_request(70, -1)
        size.set_xalign(1.0)
        row.append(size)
        kind = Gtk.Label(label="\u25b6 video" if it["video"] else "photo")
        kind.add_css_class("caption")
        kind.add_css_class("dim-label")
        kind.set_size_request(60, -1)
        row.append(kind)
        if it["name"] in self._starred:
            row.append(Gtk.Label(label="\u2605"))
        row.set_hexpand(True)
        self._attach_tile_handlers(row, it)
        return row

    def _attach_tile_handlers(self, widget, it: dict) -> None:
        widget.add_css_class("cam-item")
        self._tile_widgets[it["name"]] = widget
        click = Gtk.GestureClick()
        click.set_button(0)
        click.connect("pressed", self._on_item_click, it, widget)
        widget.add_controller(click)

    def _on_item_click(self, gesture, n_press, _x, _y, it: dict, widget) -> None:
        button = gesture.get_current_button()
        state = gesture.get_current_event_state()
        shift = bool(state & Gdk.ModifierType.SHIFT_MASK)
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        if button == 3:
            if it["name"] not in self._selection:
                self._select_only(it)
            self._show_context_menu(it, widget)
            return
        if button != 1:
            return
        if n_press == 2:
            self._open_media(it["path"])
            return
        if shift and self._anchor:
            self._select_range(self._anchor, it)
        elif ctrl:
            self._toggle_selected(it)
            self._anchor = it["name"]
        else:
            self._select_only(it)

    def _select_only(self, it: dict) -> None:
        self._selection = {it["name"]}
        self._anchor = it["name"]
        self._apply_selection_styles()

    def _toggle_selected(self, it: dict) -> None:
        if it["name"] in self._selection:
            self._selection.discard(it["name"])
        else:
            self._selection.add(it["name"])
        self._apply_selection_styles()

    def _select_range(self, anchor_name: str, it: dict) -> None:
        names = [x["name"] for x in self._items]
        if anchor_name not in names or it["name"] not in names:
            self._select_only(it)
            return
        a = names.index(anchor_name)
        b = names.index(it["name"])
        lo, hi = min(a, b), max(a, b)
        self._selection = set(names[lo:hi + 1])
        self._apply_selection_styles()

    def _apply_selection_styles(self) -> None:
        for name, widget in self._tile_widgets.items():
            if name in self._selection:
                widget.add_css_class("selected")
            else:
                widget.remove_css_class("selected")

    def _selected_items(self) -> list[dict]:
        return [x for x in self._items if x["name"] in self._selection]

    def _show_context_menu(self, it: dict, widget) -> None:
        items = self._selected_items()
        if it["name"] not in self._selection or not items:
            items = [it]
        pop = Gtk.Popover()
        pop.set_has_arrow(False)
        pop.set_parent(widget)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        for side in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{side}")(6)

        def add(label: str, cb, destructive: bool = False) -> None:
            b = Gtk.Button(label=label)
            b.add_css_class("flat")
            lbl = b.get_child()
            if isinstance(lbl, Gtk.Label):
                lbl.set_halign(Gtk.Align.START)
                lbl.set_hexpand(True)
            if destructive:
                b.add_css_class("destructive-action")

            def on_click(*_a):
                pop.popdown()
                cb()

            b.connect("clicked", on_click)
            box.append(b)

        if len(items) == 1:
            tail_item = items[0]
            add("Open", lambda: self._open_media(tail_item["path"]))
            add("Show in Files", lambda: self._show_in_files(tail_item["path"]))
            add("Rename…", lambda: self._rename_media(tail_item))
        add("Move To…", lambda: self._move_media(items, copy=False))
        add("Copy To…", lambda: self._move_media(items, copy=True))
        if len(items) == 1:
            starred = items[0]["name"] in self._starred
            add("Unstar" if starred else "Star", lambda: self._star_media(items))
        else:
            all_starred = all(x["name"] in self._starred for x in items)
            add("Unstar" if all_starred else "Star", lambda: self._star_media(items))
        add("Move to Trash", lambda: self._trash_media(items), destructive=True)
        add("Delete Permanently…", lambda: self._delete_media(items), destructive=True)
        if len(items) == 1:
            add("Properties", lambda: self._show_properties(items[0]))
        pop.set_child(box)
        pop.connect("closed", lambda *_: pop.unparent())
        pop.popup()

    def _open_media(self, path: str) -> None:
        try:
            cmd = None
            if os.path.splitext(path)[1].lower() in VIDEO_EXT and shutil.which("vlc"):
                # default video app is VLC -> open it with the title banner suppressed
                try:
                    r = subprocess.run(
                        ["xdg-mime", "query", "default", "video/mp4"],
                        capture_output=True, text=True, timeout=3,
                    )
                    if "vlc" in (r.stdout or "").lower():
                        cmd = ["vlc", "--no-video-title-show", path]
                except Exception:
                    pass
            if cmd is None:
                cmd = ["xdg-open", path]
            subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            print("opened", path, flush=True)
            if self.stack.get_visible_child_name() == "live":
                self.status.set_text("Opened " + os.path.basename(path))
        except Exception as exc:  # noqa: BLE001
            self.status.set_text(f"Could not open: {exc}")


    def _show_in_files(self, path: str) -> None:
        try:
            subprocess.Popen(
                ["xdg-open", os.path.dirname(path)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            self.status.set_text("Opened folder")
        except Exception as exc:  # noqa: BLE001
            self.status.set_text(f"Could not open folder: {exc}")

    def _dialog_window(self, title: str, child):
        w = Gtk.Window(title=title)
        w.set_transient_for(self.win)
        w.set_modal(True)
        w.set_resizable(False)
        w.set_child(child)
        w.present()
        return w

    def _rename_media(self, it: dict) -> None:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for side in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{side}")(12)
        entry = Gtk.Entry()
        entry.set_text(it["name"])
        btns = Gtk.Box(spacing=8)
        btns.set_halign(Gtk.Align.END)
        cancel = Gtk.Button(label="Cancel")
        ok = Gtk.Button(label="Rename")
        ok.add_css_class("suggested-action")
        btns.append(cancel)
        btns.append(ok)
        box.append(entry)
        box.append(btns)
        w = self._dialog_window("Rename", box)

        def do_rename(*_a):
            new = entry.get_text().strip()
            if not new or new == it["name"]:
                w.close()
                return
            if "/" in new or new in (".", ".."):
                self.status.set_text("Invalid name")
                return
            dest = os.path.join(os.path.dirname(it["path"]), new)
            if os.path.exists(dest):
                self.status.set_text("A file with that name already exists")
                return
            try:
                os.rename(it["path"], dest)
                print("renamed", it["path"], "->", dest, flush=True)
                self.status.set_text("Renamed to " + new)
            except OSError as exc:
                self.status.set_text(f"Rename failed: {exc}")
            w.close()
            self._build_library()

        ok.connect("clicked", do_rename)
        cancel.connect("clicked", lambda *_: w.close())
        entry.connect("activate", do_rename)
        entry.grab_focus()

    def _move_media(self, items: list[dict], copy: bool) -> None:
        dlg = Gtk.FileDialog(title="Copy to…" if copy else "Move to…")

        def done(d, result):
            try:
                folder = d.select_folder_finish(result)
            except Exception:
                return
            if folder is None or folder.get_path() is None:
                return
            self._transfer_media(items, folder.get_path(), copy)

        dlg.select_folder(self.win, None, done)

    def _transfer_media(self, items: list[dict], dest_dir: str, copy: bool) -> None:
        done = 0
        last_err = None
        for it in items:
            src = it["path"]
            if os.path.realpath(dest_dir) == os.path.realpath(os.path.dirname(src)):
                continue
            base, ext = os.path.splitext(os.path.basename(src))
            dest = os.path.join(dest_dir, os.path.basename(src))
            n = 2
            while os.path.exists(dest):
                dest = os.path.join(dest_dir, f"{base}-{n}{ext}")
                n += 1
            try:
                if copy:
                    shutil.copy2(src, dest)
                else:
                    shutil.move(src, dest)
                print(("copied " if copy else "moved ") + src + " -> " + dest, flush=True)
                done += 1
            except OSError as exc:
                last_err = exc
        if done:
            verb = "Copied " if copy else "Moved "
            self.status.set_text(
                verb + f"{done} item" + ("s" if done != 1 else "") + " to " + dest_dir
            )
        elif last_err is not None:
            self.status.set_text(f"Failed: {last_err}")
        else:
            self.status.set_text("Already in that folder")
        self._build_library()

    def _star_media(self, items: list[dict]) -> None:
        cfg = load_config()
        starred = set(cfg.get("starred", []))
        all_starred = all(i["name"] in starred for i in items)
        for i in items:
            if all_starred:
                starred.discard(i["name"])
            else:
                starred.add(i["name"])
        cfg["starred"] = sorted(starred)
        save_config(cfg)
        self._starred = starred
        verb = "Unstarred " if all_starred else "Starred "
        if len(items) == 1:
            self.status.set_text(verb + items[0]["name"])
        else:
            self.status.set_text(verb + f"{len(items)} items")
        print("starred set:", sorted(starred), flush=True)
        self._build_library()

    def _trash_media(self, items: list[dict]) -> None:
        done = 0
        errs = 0
        for it in items:
            try:
                r = subprocess.run(
                    ["gio", "trash", it["path"]],
                    capture_output=True, text=True, timeout=30,
                )
                if r.returncode == 0:
                    done += 1
                    print("trashed", it["path"], flush=True)
                else:
                    errs += 1
                    print(
                        "trash failed:", r.returncode,
                        (r.stderr or "").strip()[:200], flush=True,
                    )
            except Exception as exc:  # noqa: BLE001
                errs += 1
                print("trash failed:", exc, flush=True)
        if errs == 0 and done:
            self.status.set_text(
                f"Moved to Trash: {done} item" + ("s" if done != 1 else "")
            )
        elif done:
            self.status.set_text(f"Moved {done} to Trash, {errs} failed")
        else:
            self.status.set_text("Trash failed")
        self._build_library()

    def _delete_media(self, items: list[dict]) -> None:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for side in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{side}")(12)
        if len(items) == 1:
            msg = f'Delete "{items[0]["name"]}" permanently?\nThis cannot be undone.'
        else:
            msg = f"Delete {len(items)} items permanently?\nThis cannot be undone."
        lbl = Gtk.Label(label=msg)
        lbl.set_justify(Gtk.Justification.CENTER)
        btns = Gtk.Box(spacing=8)
        btns.set_halign(Gtk.Align.END)
        cancel = Gtk.Button(label="Cancel")
        dele = Gtk.Button(label="Delete Permanently")
        dele.add_css_class("destructive-action")
        btns.append(cancel)
        btns.append(dele)
        box.append(lbl)
        box.append(btns)
        w = self._dialog_window("Delete Permanently", box)

        def do_delete(*_a):
            done = 0
            for it in items:
                try:
                    os.remove(it["path"])
                    done += 1
                    print("deleted", it["path"], flush=True)
                except OSError as exc:
                    print("delete failed:", it["path"], exc, flush=True)
            self.status.set_text(
                f"Deleted {done} item" + ("s" if done != 1 else "")
            )
            w.close()
            self._build_library()

        dele.connect("clicked", do_delete)
        cancel.connect("clicked", lambda *_: w.close())

    def _show_properties(self, it: dict) -> None:
        created = dt.datetime.fromtimestamp(it["mtime"]).strftime("%B %d, %Y  %H:%M")
        rows = [
            ("Name", it["name"]),
            ("Folder", os.path.dirname(it["path"])),
            ("Size", f"{fmt_size(it['size'])}  ({it['size']:,} bytes)"),
            ("Modified", created),
            ("Type", "Video" if it["video"] else "Photo"),
        ]
        if it["video"]:
            try:
                r = subprocess.run(
                    ["ffprobe", "-v", "error", "-show_entries",
                     "format=duration:stream=codec_type,width,height",
                     "-of", "default=nw=1", it["path"]],
                    capture_output=True, text=True, timeout=10,
                )
                vals: dict[str, str] = {}
                for line in r.stdout.splitlines():
                    if "=" in line:
                        k, v = line.split("=", 1)
                        vals.setdefault(k, v)
                if "duration" in vals:
                    try:
                        dur = float(vals["duration"])
                        rows.append(("Duration", f"{int(dur // 60)}:{dur % 60:04.1f}"))
                    except ValueError:
                        pass
                if "width" in vals and "height" in vals:
                    rows.append(("Resolution", f"{vals['width']}\u00d7{vals['height']}"))
                rows.append(("Audio", "yes" if "codec_type=audio" in r.stdout else "no"))
            except Exception:
                pass
        else:
            try:
                from PIL import Image

                with Image.open(it["path"]) as im:
                    rows.append(("Resolution", f"{im.width}\u00d7{im.height}"))
            except Exception:
                pass

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for side in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{side}")(12)
        grid = Gtk.Grid()
        grid.set_column_spacing(14)
        grid.set_row_spacing(4)
        for i, (k, v) in enumerate(rows):
            kl = Gtk.Label(label=k)
            kl.add_css_class("dim-label")
            kl.set_halign(Gtk.Align.END)
            vl = Gtk.Label(label=v)
            vl.set_halign(Gtk.Align.START)
            vl.set_selectable(True)
            vl.set_wrap(True)
            vl.set_max_width_chars(48)
            grid.attach(kl, 0, i, 1, 1)
            grid.attach(vl, 1, i, 1, 1)
        close = Gtk.Button(label="Close")
        close.set_halign(Gtk.Align.END)
        close.connect("clicked", lambda *_: w.close())
        box.append(grid)
        box.append(close)
        w = self._dialog_window("Properties", box)

    def on_record(self, *_args) -> None:
        if self._rec is None:
            self._start_recording()
        else:
            self._stop_recording()

    def _start_recording(self) -> None:
        global _recording_flag, _audio_on
        with _lock:
            frame = _latest
            fps = _fps
        if frame is None:
            self.status.set_text("no frame yet")
            return
        os.makedirs(PHOTO_DIR, exist_ok=True)
        base = "camera-" + dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        path = os.path.join(PHOTO_DIR, base + ".mp4")
        n = 2
        while os.path.exists(path):
            path = os.path.join(PHOTO_DIR, f"{base}-{n}.mp4")
            n += 1
        fps = max(5, min(60, int(round(fps or 30))))
        cmd = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-nostdin",
            "-f", "mjpeg", "-framerate", str(fps), "-i", "pipe:0",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
            "-an", "-movflags", "+faststart", path,
        ]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        while True:
            try:
                _record_queue.get_nowait()
            except queue.Empty:
                break
        _recording_flag = True
        writer = threading.Thread(target=self._writer_loop, args=(proc,), daemon=True)
        rec: dict = {
            "proc": proc, "path": path, "writer": writer, "started": time.monotonic(),
            "audio": None, "audio_thread": None, "wav": None,
            "audio_used": False, "stopped": None,
        }
        _audio_on = self.audio_chk.get_active()
        rec["audio_used"] = _audio_on
        sel = self.audio_dd.get_selected()
        if self._audio_sources and 0 <= sel < len(self._audio_sources):
            src = self._audio_sources[sel]
            wav = path[:-4] + ".wav"
            acmd = [
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin",
                *src["args"], "-ar", "48000", "-ac", "1", "-f", "s16le", "pipe:1",
            ]
            aproc = subprocess.Popen(acmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            rec["audio"] = aproc
            rec["wav"] = wav
            rec["audio_thread"] = threading.Thread(
                target=self._audio_loop, args=(aproc, wav, rec), daemon=True
            )
        self._rec = rec
        writer.start()
        if rec["audio_thread"] is not None:
            rec["audio_thread"].start()
        self.record_btn.set_label("Stop")
        self.record_btn.add_css_class("destructive-action")
        if self.stack.get_visible_child_name() == "live":
            self.status.set_text("Recording  0:00")
        print(
            f"recording {path} (fps={fps} audio={'on' if _audio_on else 'off'})",
            flush=True,
        )
        GLib.timeout_add(1000, self._recording_tick)

    def _audio_loop(self, aproc, wav_path: str, rec: dict) -> None:
        """Collect 48 kHz mono PCM from the mic; write silence while the box is off."""
        rate = 48000
        t0 = rec["started"]
        written = 0
        try:
            with open(wav_path, "wb") as fh:
                fh.write(b"\x00" * 44)
                while True:
                    data = aproc.stdout.read(4096)
                    if not data:
                        break
                    if not _audio_on:
                        continue
                    now = time.monotonic()
                    target = int((now - t0) * rate)
                    if target > written:
                        pad = target - written
                        fh.write(b"\x00" * (2 * pad))
                        written += pad
                    fh.write(data)
                    written += len(data) // 2
                end = int(((rec.get("stopped") or time.monotonic()) - t0) * rate)
                if end > written:
                    fh.write(b"\x00" * (2 * (end - written)))
                    written = end
                data_bytes = written * 2
                fh.seek(0)
                fh.write(struct.pack(
                    "<4sI4s4sIHHIIHH4sI",
                    b"RIFF", 36 + data_bytes, b"WAVE", b"fmt ", 16,
                    1, 1, rate, rate * 2, 2, 16, b"data", data_bytes,
                ))
        except Exception as exc:  # noqa: BLE001
            print("audio capture failed:", exc, flush=True)

    def _writer_loop(self, proc) -> None:
        while True:
            frame = _record_queue.get()
            if frame is None:
                break
            try:
                proc.stdin.write(frame)
            except (BrokenPipeError, ValueError, OSError):
                break
        try:
            proc.stdin.close()
        except Exception:
            pass

    def _recording_tick(self) -> bool:
        rec = self._rec
        if rec is None:
            return False
        el = int(time.monotonic() - rec["started"])
        if self.stack.get_visible_child_name() == "live":
            self.status.set_text(f"Recording  {el // 60}:{el % 60:02d}")
        return True

    def _mux_audio(self, video_path: str, wav_path: str) -> None:
        tmp = video_path[:-4] + ".mux.mp4"
        cmd = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-i", video_path, "-i", wav_path,
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
            "-af", "apad", "-shortest", "-movflags", "+faststart", tmp,
        ]
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=180)
            if r.returncode == 0 and os.path.exists(tmp) and os.path.getsize(tmp) > 0:
                os.replace(tmp, video_path)
                print("audio muxed into", video_path, flush=True)
            else:
                print(
                    "audio mux failed:",
                    (r.stderr or b"").decode(errors="replace")[:300], flush=True,
                )
                if os.path.exists(tmp):
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass
        except Exception as exc:  # noqa: BLE001
            print("audio mux error:", exc, flush=True)

    def _stop_recording(self) -> None:
        global _recording_flag
        rec = self._rec
        if rec is None:
            return
        self._rec = None
        _recording_flag = False
        rec["stopped"] = time.monotonic()
        try:
            _record_queue.put(None, timeout=1)
        except queue.Full:
            pass
        aproc = rec.get("audio")
        if aproc is not None:
            try:
                aproc.kill()
            except Exception:
                pass
            try:
                rec["audio_thread"].join(timeout=4)
            except Exception:
                pass
        proc = rec["proc"]
        rec["writer"].join(timeout=4)
        try:
            proc.send_signal(signal.SIGINT)
        except Exception:
            pass
        try:
            _out, err = proc.communicate(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
            _out, err = proc.communicate()
        errtext = (err or b"").decode(errors="replace").strip()
        if errtext:
            print("ffmpeg:", errtext[:500], flush=True)
        self.record_btn.set_label("Record")
        self.record_btn.remove_css_class("destructive-action")
        size = os.path.getsize(rec["path"]) if os.path.exists(rec["path"]) else 0
        if size > 0:
            if rec.get("audio_used") and rec.get("wav") and os.path.exists(rec["wav"]):
                self._mux_audio(rec["path"], rec["wav"])
            if rec.get("wav") and os.path.exists(rec["wav"]):
                try:
                    os.remove(rec["wav"])
                except OSError:
                    pass
            if self.stack.get_visible_child_name() == "live":
                self.status.set_text("Saved  " + os.path.basename(rec["path"]))
                self.status.set_tooltip_text(rec["path"])
            print("recording saved", rec["path"], size, flush=True)
            if self.stack.get_visible_child_name() == "library":
                self._build_library()
        else:
            self.status.set_text("Recording failed — see log")

    def _on_close(self, *_args):
        if self._rec is not None:
            self._stop_recording()
        return False

    def on_fullscreen(self, *_args) -> None:
        if self.win.is_fullscreen():
            self.win.unfullscreen()
        else:
            self.win.fullscreen()

    def on_key(self, _controller, keyval, _keycode, _state):
        if keyval == Gdk.KEY_space:
            self.on_snap()
            return True
        if keyval == Gdk.KEY_r or keyval == Gdk.KEY_R:
            self.on_record()
            return True
        if keyval == Gdk.KEY_l or keyval == Gdk.KEY_L:
            self.on_library()
            return True
        if keyval == Gdk.KEY_F11:
            self.on_fullscreen()
            return True
        return False


def main() -> int:
    if "--list" in sys.argv[1:]:
        cams = list_cameras()
        if not cams:
            print("no cameras found")
        for cam in cams:
            print(f"{cam['label']}\t{cam['path']}\t{cam['key']}")
        return 0
    app = CameraApp()
    return app.run(None)


if __name__ == "__main__":
    raise SystemExit(main())
