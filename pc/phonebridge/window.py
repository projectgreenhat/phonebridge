"""Tk control window: live preview and every control. All Tk calls happen on the main thread.

Other threads (tray, single-instance listener) only call request_show()/request_quit(), which set events
that the Tk loop polls.
"""
import logging
import threading
import tkinter as tk
from tkinter import colorchooser, filedialog, ttk

from PIL import Image, ImageDraw, ImageTk

from .bridge import Bridge

log = logging.getLogger(__name__)

PREVIEW_W, PREVIEW_H = 480, 270
PREVIEW_MS = 66      # ~15 fps
METER_MS = 66        # ~15 fps
REFRESH_MS = 250
EVENT_MS = 100


def _placeholder(text: str) -> Image.Image:
    img = Image.new("RGB", (PREVIEW_W, PREVIEW_H), (45, 45, 48))
    d = ImageDraw.Draw(img)
    box = d.textbbox((0, 0), text)
    d.text(((PREVIEW_W - (box[2] - box[0])) / 2, (PREVIEW_H - (box[3] - box[1])) / 2), text, fill=(190, 190, 190))
    return img


class Window:
    def __init__(self, bridge: Bridge, root: tk.Tk | None = None):
        self.b = bridge
        self.cfg = bridge.cfg
        self.root = root or tk.Tk()
        self._show_ev = threading.Event()
        self._show_waiters: list = []
        self.restart = False
        self._quit_ev = threading.Event()
        self._visible = False
        self._preview_job = None
        self._dragging: set[str] = set()
        self._last_shown_frame = None
        self.on_quit = None  # callable, run on the main thread before the window is destroyed

        r = self.root
        r.title("PhoneBridge")
        r.resizable(False, False)
        style = ttk.Style(r)
        if "vista" in style.theme_names():
            style.theme_use("vista")
        r.protocol("WM_DELETE_WINDOW", self.hide)
        self._build()
        r.withdraw()
        r.after(EVENT_MS, self._poll_events)
        r.after(REFRESH_MS, self._refresh)

    # ---- thread-safe requests ------------------------------------------------------------------

    def request_show(self) -> threading.Event:
        """Returns an event that is set once the window is really on screen."""
        done = threading.Event()
        self._show_waiters.append(done)
        self._show_ev.set()
        return done

    def request_quit(self):
        self._quit_ev.set()

    # ---- build ---------------------------------------------------------------------------------

    def _build(self):
        r = self.root
        pad = {"padx": 8, "pady": 4}
        main = ttk.Frame(r, padding=10)
        main.grid(row=0, column=0, sticky="nsew")

        left = ttk.Frame(main)
        left.grid(row=0, column=0, sticky="n", padx=(0, 12))
        self.preview = ttk.Label(left, borderwidth=1, relief="sunken")
        self.preview.grid(row=0, column=0)
        self._ph_cam_off = ImageTk.PhotoImage(_placeholder("Camera off"))
        self._ph_wait = ImageTk.PhotoImage(_placeholder("Waiting for video..."))
        self._photo = self._ph_cam_off
        self.preview.configure(image=self._photo)

        right = ttk.Frame(main)
        right.grid(row=0, column=1, sticky="n")
        right.columnconfigure(0, weight=1)

        # Microphone
        f = ttk.LabelFrame(right, text="Microphone")
        f.grid(row=0, column=0, sticky="ew", pady=(0, 6)); f.columnconfigure(0, weight=1)
        self.v_mic = tk.BooleanVar()
        f.columnconfigure(1, weight=1)
        ttk.Checkbutton(f, text="On", variable=self.v_mic,
                        command=lambda: self.b.set_mic(self.v_mic.get())).grid(row=0, column=0, sticky="w", **pad)
        ttk.Label(f, text="Mic").grid(row=1, column=0, sticky="w", **pad)
        self.v_micdev = tk.StringVar(value="Auto")
        self.w_micdev = ttk.Combobox(f, textvariable=self.v_micdev, state="readonly", width=14,
                                     values=("Auto",))
        self.w_micdev.grid(row=1, column=1, columnspan=2, sticky="e", **pad)
        self.w_micdev.bind("<<ComboboxSelected>>", self._on_mic_device)
        self.v_nr = tk.BooleanVar(value=True)
        self.w_nr = ttk.Checkbutton(f, text="Noise reduction", variable=self.v_nr,
                                    command=lambda: self.b.set_mic_mode("voice" if self.v_nr.get() else "raw"))
        self.w_nr.grid(row=2, column=0, columnspan=3, sticky="w", **pad)
        self.v_gain = tk.DoubleVar(value=0)
        self.l_gain = ttk.Label(f, text="+0 dB", width=7, anchor="e")
        self.w_gain = self._scale(f, 3, "Boost", self.v_gain, 0, 30, self.l_gain,
                                  lambda v: f"+{round(v)} dB", lambda v: self.cfg.set(mic_gain_db=float(round(v))), "gain")
        ttk.Label(f, text="Level").grid(row=4, column=0, sticky="w", **pad)
        self.meter = tk.Canvas(f, width=170, height=10, highlightthickness=1, highlightbackground="#999",
                               background="#eee")
        self.meter.grid(row=4, column=1, sticky="ew", padx=4, pady=4)
        self._meter_bar = self.meter.create_rectangle(0, 0, 0, 10, width=0, fill="#2ea043")
        self._meter_job = None

        # Camera
        f = ttk.LabelFrame(right, text="Camera")
        f.grid(row=1, column=0, sticky="ew", pady=(0, 6))
        f.columnconfigure(1, weight=1)
        self.v_cam = tk.BooleanVar()
        ttk.Checkbutton(f, text="On", variable=self.v_cam,
                        command=lambda: self.b.set_cam(self.v_cam.get())).grid(row=0, column=0, sticky="w", **pad)
        self.v_facing = tk.StringVar(value="front")
        ff = ttk.Frame(f); ff.grid(row=0, column=1, sticky="e", **pad)
        self.w_facing = [ttk.Radiobutton(ff, text=t, value=v, variable=self.v_facing,
                                         command=lambda: self.b.set_facing(self.v_facing.get()))
                         for t, v in (("Front", "front"), ("Back", "back"))]
        for w in self.w_facing:
            w.pack(side="left", padx=4)
        self.v_torch = tk.BooleanVar()
        self.w_torch = ttk.Checkbutton(f, text="Flash", variable=self.v_torch,
                                       command=lambda: self.b.set_torch(self.v_torch.get()))
        self.w_torch.grid(row=1, column=0, sticky="w", **pad)
        self.v_quality = tk.StringVar(value="720p")
        qf = ttk.Frame(f); qf.grid(row=1, column=1, sticky="e", **pad)
        ttk.Label(qf, text="Quality").pack(side="left", padx=4)
        for t in ("720p", "1080p"):
            ttk.Radiobutton(qf, text=t, value=t, variable=self.v_quality,
                            command=lambda: self.b.set_quality(self.v_quality.get())).pack(side="left", padx=4)
        self.v_zoom = tk.DoubleVar(value=1.0)
        self.l_zoom = ttk.Label(f, text="1.0x", width=6, anchor="e")
        self.w_zoom = self._scale(f, 2, "Zoom", self.v_zoom, 1.0, 1.0001, self.l_zoom,
                                  lambda v: f"{v:.1f}x", lambda v: self.b.set_zoom(round(v, 2)), "zoom")
        self.v_exp = tk.DoubleVar(value=0)
        self.l_exp = ttk.Label(f, text="0", width=6, anchor="e")
        self.w_exp = self._scale(f, 3, "Brightness", self.v_exp, 0, 0.0001, self.l_exp,
                                 lambda v: f"{round(v):+d}", lambda v: self.b.set_exposure(int(round(v))), "exp")

        # Picture
        f = ttk.LabelFrame(right, text="Picture")
        f.grid(row=2, column=0, sticky="ew", pady=(0, 6)); f.columnconfigure(1, weight=1)
        ttk.Label(f, text="Framing").grid(row=0, column=0, sticky="w", **pad)
        self.v_framing = tk.StringVar(value="fill")
        pf = ttk.Frame(f); pf.grid(row=0, column=1, sticky="e", **pad)
        for t, v in (("Fill", "fill"), ("Fit", "fit")):
            ttk.Radiobutton(pf, text=t, value=v, variable=self.v_framing,
                            command=lambda: self.cfg.set(framing=self.v_framing.get())).pack(side="left", padx=4)
        ttk.Label(f, text="Rotation").grid(row=1, column=0, sticky="w", **pad)
        self.v_rot = tk.StringVar(value="Auto")
        self.w_rot = ttk.Combobox(f, textvariable=self.v_rot, state="readonly", width=8,
                                  values=("Auto", "0", "90", "180", "270"))
        self.w_rot.grid(row=1, column=1, sticky="e", **pad)
        self.w_rot.bind("<<ComboboxSelected>>", self._on_rotation)
        self.v_mirror = tk.BooleanVar()
        ttk.Checkbutton(f, text="Mirror", variable=self.v_mirror,
                        command=lambda: self.cfg.set(mirror=self.v_mirror.get())).grid(
            row=2, column=0, columnspan=2, sticky="w", **pad)

        # Background
        # Under the preview, so the window stays short enough for laptop screens.
        f = ttk.LabelFrame(left, text="Background")
        f.grid(row=1, column=0, sticky="ew", pady=(10, 0)); f.columnconfigure(1, weight=1)
        self.v_bg = tk.StringVar(value="none")
        bf = ttk.Frame(f); bf.grid(row=0, column=0, columnspan=3, sticky="w", **pad)
        for t, v in (("None", "none"), ("Blur", "blur"), ("Colour", "color"), ("Image", "image")):
            ttk.Radiobutton(bf, text=t, value=v, variable=self.v_bg,
                            command=lambda: self.cfg.set(bg_mode=self.v_bg.get())).pack(side="left", padx=4)
        ttk.Button(f, text="Choose colour...", command=self._choose_colour).grid(row=1, column=0, sticky="w", **pad)
        self.swatch = tk.Label(f, width=4, relief="sunken", borderwidth=1)
        self.swatch.grid(row=1, column=1, sticky="w", **pad)
        ttk.Button(f, text="Choose image...", command=self._choose_image).grid(row=2, column=0, sticky="w", **pad)
        self.l_image = ttk.Label(f, text="", width=22, anchor="w")
        self.l_image.grid(row=2, column=1, columnspan=2, sticky="w", **pad)
        self.v_blur = tk.DoubleVar(value=25)
        self.l_blur = ttk.Label(f, text="25", width=6, anchor="e")
        self._scale(f, 3, "Blur strength", self.v_blur, 5, 60, self.l_blur,
                    lambda v: f"{round(v)}", lambda v: self.cfg.set(bg_blur=int(round(v))), "blur", span=3)

        # Status bar
        self.v_status = tk.StringVar()
        ttk.Separator(r).grid(row=1, column=0, sticky="ew")
        bar = ttk.Frame(r); bar.grid(row=2, column=0, sticky="ew"); bar.columnconfigure(0, weight=1)
        ttk.Label(bar, textvariable=self.v_status, anchor="w", padding=(10, 3)).grid(row=0, column=0, sticky="ew")
        # Also here, not only in the tray menu, so the app can be controlled if the tray icon is missing.
        ttk.Button(bar, text="Restart", command=self._restart).grid(row=0, column=1, padx=4, pady=4)
        ttk.Button(bar, text="Quit", command=self.quit).grid(row=0, column=2, padx=(0, 10), pady=4)

    def _scale(self, parent, row, label, var, lo, hi, value_label, fmt, on_release, key, span=1):
        """Label + horizontal scale + value label; sends on release, label follows while dragging."""
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", padx=8, pady=4)
        sc = ttk.Scale(parent, from_=lo, to=hi, orient="horizontal", variable=var, length=170,
                       command=lambda _v: value_label.configure(text=fmt(var.get())))
        sc.grid(row=row, column=1, columnspan=span, sticky="ew", padx=4, pady=4)
        value_label.grid(row=row, column=1 + span, sticky="e", padx=(0, 8))

        def press(_e):
            self._dragging.add(key)

        def release(_e):
            self._dragging.discard(key)
            on_release(var.get())
        sc.bind("<ButtonPress-1>", press)
        sc.bind("<ButtonRelease-1>", release)
        return sc

    # ---- actions -------------------------------------------------------------------------------

    def _on_rotation(self, _e=None):
        v = self.v_rot.get()
        self.cfg.set(rotation="auto" if v == "Auto" else int(v))

    def _on_mic_device(self, _e=None):
        self.b.set_mic_device({"Auto": "auto", "Main (bottom)": "bottom", "Top (back)": "back"}
                              .get(self.v_micdev.get(), "auto"))

    def _update_meter(self):
        self._meter_job = None
        if not self._visible:
            return
        lvl = min(1.0, max(0.0, float(self.b.audio.level))) if self.b.connected else 0.0
        w = int(self.meter.winfo_width() or 170)
        colour = "#d73a49" if lvl > 0.95 else "#e3a008" if lvl > 0.7 else "#2ea043"
        self.meter.coords(self._meter_bar, 0, 0, int(w * lvl), 12)
        self.meter.itemconfigure(self._meter_bar, fill=colour)
        self._meter_job = self.root.after(METER_MS, self._update_meter)

    def _choose_colour(self):
        _rgb, hexv = colorchooser.askcolor(color=self.cfg["bg_color"], parent=self.root, title="Background colour")
        if hexv:
            self.cfg.set(bg_color=hexv, bg_mode="color")

    def _choose_image(self):
        path = filedialog.askopenfilename(parent=self.root, title="Background image",
                                          filetypes=[("Images", "*.jpg *.jpeg *.png"), ("All files", "*.*")])
        if path:
            self.cfg.set(bg_image=path, bg_mode="image")

    # ---- show / hide ---------------------------------------------------------------------------

    def show(self):
        r = self.root
        r.deiconify()
        r.lift()
        try:
            r.attributes("-topmost", True); r.after(200, lambda: r.attributes("-topmost", False))
            r.focus_force()
        except tk.TclError:
            pass
        self._visible = True
        self._sync()
        if self._preview_job is None:
            self._preview_job = r.after(PREVIEW_MS, self._update_preview)
        if self._meter_job is None:
            self._meter_job = r.after(METER_MS, self._update_meter)

    def hide(self):
        self._visible = False
        if self._meter_job is not None:
            self.root.after_cancel(self._meter_job)
            self._meter_job = None
        if self._preview_job is not None:
            self.root.after_cancel(self._preview_job)
            self._preview_job = None
        self.root.withdraw()

    def _poll_events(self):
        if self._quit_ev.is_set():
            self.quit()
            return
        if self._show_ev.is_set():
            self._show_ev.clear()
            self.show()
            while self._show_waiters:
                self._show_waiters.pop().set()
        self.root.after(EVENT_MS, self._poll_events)

    def _restart(self):
        self.restart = True
        self.quit()

    def quit(self):
        if self.on_quit:
            try:
                self.on_quit()
            except Exception:
                log.exception("quit handler failed")
        self.root.destroy()

    def mainloop(self):
        self.root.mainloop()

    # ---- periodic updates ----------------------------------------------------------------------

    def _update_preview(self):
        self._preview_job = None
        if not self._visible:
            return
        frame = self.b.processor.latest
        if frame is None:
            want_cam = self.b.phone.get("cam") if self.b.connected else self.b.want["cam"]
            photo = self._ph_wait if want_cam else self._ph_cam_off
            if photo is not self._photo:
                self._photo = photo
                self.preview.configure(image=photo)
            self._last_shown_frame = None
        elif frame is not self._last_shown_frame:
            self._last_shown_frame = frame
            img = Image.fromarray(frame).resize((PREVIEW_W, PREVIEW_H), Image.BILINEAR)
            self._photo = ImageTk.PhotoImage(img)
            self.preview.configure(image=self._photo)
        self._preview_job = self.root.after(PREVIEW_MS, self._update_preview)

    def _refresh(self):
        try:
            if self._visible:
                self._sync()
        except Exception:
            log.exception("window refresh failed")
        self.root.after(REFRESH_MS, self._refresh)

    def _sync(self):
        b, cfg, p = self.b, self.cfg, self.b.phone
        on = bool(p) and b.connected
        self.v_mic.set(bool(p.get("mic")) if on else b.want["mic"])
        names = {"bottom": "Main (bottom)", "back": "Top (back)"}
        devs = [names[d] for d in ("bottom", "back") if d in (p.get("micDevices") or [])]
        self.w_micdev.configure(values=["Auto"] + devs)
        if on:
            self.v_micdev.set(names.get(p.get("micDevice", "auto"), "Auto"))
            self.v_nr.set(p.get("micMode", "voice") != "raw")
        self.w_micdev.state(["!disabled"] if on else ["disabled"])
        self.w_nr.state(["!disabled"] if on else ["disabled"])
        if "gain" not in self._dragging:
            g = float(cfg["mic_gain_db"])
            self.v_gain.set(g)
            self.l_gain.configure(text=f"+{round(g)} dB")
        self.w_gain.state(["!disabled"] if on else ["disabled"])
        cam = bool(p.get("cam")) if on else b.want["cam"]
        self.v_cam.set(cam)
        self.v_facing.set(p.get("facing", "front") if on else self.v_facing.get())
        for w in self.w_facing:
            w.state(["!disabled"] if on else ["disabled"])
        self.v_torch.set(bool(p.get("torch")))
        can_torch = on and bool(p.get("cam")) and bool(p.get("torchAvailable"))
        self.w_torch.state(["!disabled"] if can_torch else ["disabled"])
        if on:
            self.v_quality.set(p.get("quality", "720p"))
        if "zoom" not in self._dragging:
            mz = max(1.0001, float(p.get("maxZoom", 1.0) or 1.0))
            self.w_zoom.configure(to=mz)
            self.v_zoom.set(float(p.get("zoom", 1.0) or 1.0))
            self.l_zoom.configure(text=f"{self.v_zoom.get():.1f}x")
        self.w_zoom.state(["!disabled"] if on and p.get("maxZoom", 1) > 1 else ["disabled"])
        if "exp" not in self._dragging:
            lo, hi = int(p.get("exposureMin", 0)), int(p.get("exposureMax", 0))
            self.w_exp.configure(from_=lo, to=max(hi, lo + 0.0001))
            self.v_exp.set(int(p.get("exposure", 0)))
            self.l_exp.configure(text=f"{int(p.get('exposure', 0)):+d}")
        self.w_exp.state(["!disabled"] if on and p.get("exposureMax", 0) > p.get("exposureMin", 0) else ["disabled"])
        self.v_framing.set(cfg["framing"])
        rot = cfg["rotation"]
        self.v_rot.set("Auto" if rot == "auto" else str(rot))
        self.v_mirror.set(bool(cfg["mirror"]))
        self.v_bg.set(cfg["bg_mode"])
        try:
            self.swatch.configure(bg=cfg["bg_color"])
        except tk.TclError:
            pass
        img = cfg["bg_image"]
        self.l_image.configure(text=img.replace("\\", "/").rsplit("/", 1)[-1][:28] if img else "(none)")
        if "blur" not in self._dragging:
            self.v_blur.set(cfg["bg_blur"])
            self.l_blur.configure(text=str(int(cfg["bg_blur"])))
        parts = [b.status]
        if on:
            parts.append(f"Mic {'on' if p.get('mic') else 'off'}")
            parts.append(f"Camera {'on' if p.get('cam') else 'off'}")
            if p.get("cam") and p.get("width"):
                parts.append(f"{p.get('width')}x{p.get('height')} @ {p.get('fps')} fps")
        self.v_status.set("  |  ".join(parts))
