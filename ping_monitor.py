"""
MyNet Ping Monitor
------------------
Ekadhik IP/destination e ek sathe ping kore. Packet loss hole beep (awaj) dey.

Chalanor niyom (Windows):
    1. python.org theke Python 3 install korun ("Add to PATH" tick diben).
    2. ping_monitor.py file e double-click korun, othoba:  python ping_monitor.py
Kono extra package lagbe na.
"""

import ipaddress
import json
import os
import platform
import re
import socket
import subprocess
import sys
import queue
import threading
import time
import tkinter as tk
from collections import deque
from datetime import datetime
from tkinter import messagebox, simpledialog, ttk

IS_WINDOWS = platform.system() == "Windows"
APP_DIR = os.path.dirname(os.path.abspath(sys.argv[0]))
CONFIG_FILE = os.path.join(APP_DIR, "ping_monitor_hosts.json")
LOG_FILE = os.path.join(APP_DIR, "ping_monitor_log.txt")

DEFAULT_TIMEOUT_MS = 1000
DEFAULT_HOSTS = [
    {"name": "Google DNS", "host": "8.8.8.8", "timeout_ms": 1000},
    {"name": "Cloudflare DNS", "host": "1.1.1.1", "timeout_ms": 1000},
    {"name": "Facebook", "host": "facebook.com", "timeout_ms": 1000},
]

if IS_WINDOWS:
    import winsound


def is_ip(value):
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return False


def resolve_ip(host):
    """Host name theke IP ber kore. Na pele None."""
    if is_ip(host):
        return host
    try:
        return socket.gethostbyname(host)
    except OSError:
        return None


def reverse_name(ip):
    """IP theke host name (reverse DNS). Na pele None."""
    try:
        return socket.gethostbyaddr(ip)[0]
    except OSError:
        return None


def do_ping(host, timeout_ms):
    """Ekta ping pathay. Reply pele RTT (ms) dey, na pele None."""
    if IS_WINDOWS:
        cmd = ["ping", "-n", "1", "-w", str(timeout_ms), host]
        flags = 0x08000000  # CREATE_NO_WINDOW: kalo console window ashbe na
    else:
        cmd = ["ping", "-c", "1", "-W", str(max(1, timeout_ms // 1000)), host]
        flags = 0
    try:
        out = subprocess.run(
            cmd, capture_output=True, text=True, errors="ignore",
            timeout=timeout_ms / 1000 + 3, creationflags=flags,
        ).stdout
    except Exception:
        return None
    # "TTL=" thaklei asol reply (Windows e "Destination host unreachable" o code 0 dey)
    if "ttl=" not in out.lower():
        return None
    m = re.search(r"time[=<]\s*([\d.]+)", out, re.IGNORECASE)
    return float(m.group(1)) if m else 0.0


class HostWorker:
    def __init__(self, name, host, timeout_ms=DEFAULT_TIMEOUT_MS):
        self.name = name
        self.host = host
        self.timeout_ms = timeout_ms
        self.ip = host if is_ip(host) else None
        self.host_name = None if is_ip(host) else host  # IP dile reverse DNS theke ashbe
        self.sent = 0
        self.lost = 0
        self.consecutive_lost = 0
        self.last_rtt = None
        self.recent = []  # sesh 20 ta result (True = ok)
        self.rtts = []  # sesh 20 ta ping er ms (loss hole None)
        self.history = deque(maxlen=3600)  # graph er jonno (somoy, ms ba None)
        self.last_down_at = None
        self.stop_event = threading.Event()
        self.thread = None

    @property
    def loss_pct(self):
        return (self.lost / self.sent * 100) if self.sent else 0.0

    @property
    def recent_loss_pct(self):
        if not self.recent:
            return 0.0
        return self.recent.count(False) / len(self.recent) * 100

    @property
    def jitter(self):
        """Por por duita safol ping er ms er gor parthokko (sesh 20 ta theke)."""
        diffs = [abs(a - b) for a, b in zip(self.rtts, self.rtts[1:])
                 if a is not None and b is not None]
        return sum(diffs) / len(diffs) if diffs else None

    def sparkline(self):
        """Sesh 20 ta ping er choto bar graph: ▁▂▃▄▅▆▇█, loss = ×"""
        good = [v for v in self.rtts if v is not None]
        lo = min(good, default=0)
        rng = max(max(good, default=0) - lo, 10.0)  # 10 ms er kom uthanama choto dekhabe
        bars = "▁▂▃▄▅▆▇█"
        out = []
        for v in self.rtts:
            if v is None:
                out.append("×")
            else:
                out.append(bars[min(7, int((v - lo) / rng * 7.999))])
        return "".join(out)

    def reset(self):
        self.sent = self.lost = self.consecutive_lost = 0
        self.recent.clear()
        self.rtts.clear()
        self.history.clear()
        self.last_rtt = None


class App:
    def __init__(self, root):
        self.root = root
        root.title("MyNet Ping Monitor")
        root.geometry("1280x560")
        root.minsize(820, 400)

        self.workers = []
        self.running = False
        self.muted = tk.BooleanVar(value=False)
        self.interval = tk.DoubleVar(value=1.0)
        self.new_timeout = tk.IntVar(value=DEFAULT_TIMEOUT_MS)
        self.alert_after = tk.IntVar(value=1)
        self.high_ms = tk.IntVar(value=150)
        self.up_sound = tk.BooleanVar(value=True)
        self.graph_windows = []
        self.last_beep = 0.0

        self._build_ui()
        self._load_hosts()
        self._refresh_table()
        root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ---------- UI ----------
    def _build_ui(self):
        top = ttk.Frame(self.root, padding=8)
        top.pack(fill="x")

        ttk.Label(top, text="Name:").pack(side="left")
        self.name_entry = ttk.Entry(top, width=18)
        self.name_entry.pack(side="left", padx=(2, 8))
        ttk.Label(top, text="IP / Host:").pack(side="left")
        self.host_entry = ttk.Entry(top, width=22)
        self.host_entry.pack(side="left", padx=(2, 8))
        self.host_entry.bind("<Return>", lambda e: self._add_host())
        ttk.Label(top, text="Timeout (ms):").pack(side="left")
        ttk.Spinbox(top, from_=10, to=30000, increment=10, width=6,
                    textvariable=self.new_timeout).pack(side="left", padx=(2, 8))
        ttk.Button(top, text="+ Add", command=self._add_host).pack(side="left")
        ttk.Button(top, text="Timeout set", command=self._set_timeout_selected).pack(side="left", padx=(4, 0))
        ttk.Button(top, text="Remove", command=self._remove_selected).pack(side="left", padx=4)
        ttk.Button(top, text="Reset count", command=self._reset_counts).pack(side="left")

        opts = ttk.Frame(self.root, padding=(8, 0, 8, 6))
        opts.pack(fill="x")
        ttk.Label(opts, text="Interval (sec):").pack(side="left")
        ttk.Spinbox(opts, from_=0.5, to=60, increment=0.5, width=5,
                    textvariable=self.interval).pack(side="left", padx=(2, 10))
        ttk.Label(opts, text="Awaj dibe koyta loss por por:").pack(side="left")
        ttk.Spinbox(opts, from_=1, to=20, width=4,
                    textvariable=self.alert_after).pack(side="left", padx=(2, 10))
        ttk.Label(opts, text="High latency (ms):").pack(side="left")
        ttk.Spinbox(opts, from_=10, to=2000, increment=10, width=6,
                    textvariable=self.high_ms).pack(side="left", padx=(2, 10))
        ttk.Checkbutton(opts, text="Mute", variable=self.muted).pack(side="left")
        ttk.Checkbutton(opts, text="Thik hole o awaj", variable=self.up_sound).pack(side="left", padx=(8, 0))

        self.start_btn = ttk.Button(opts, text="▶ Start", command=self._toggle)
        self.start_btn.pack(side="right")
        ttk.Button(opts, text="Traceroute", command=self._traceroute_selected).pack(side="right", padx=4)
        ttk.Button(opts, text="Graph", command=self._open_graph).pack(side="right")

        cols = ("name", "host", "ip", "timeout", "status", "rtt", "jitter", "spark", "sent", "lost", "loss", "recent", "down")
        self.tree = ttk.Treeview(self.root, columns=cols, show="headings")
        heads = {
            "name": ("Name", 140), "host": ("Host", 150), "ip": ("IP", 120), "timeout": ("Timeout ms", 90), "status": ("Status", 90),
            "rtt": ("Last ms", 65), "jitter": ("Jitter ms", 70),
            "spark": ("Sesh 20 ping", 170), "sent": ("Sent", 60), "lost": ("Lost", 60),
            "loss": ("Loss %", 70), "recent": ("Sesh 20 te loss", 110),
            "down": ("Sesh loss somoy", 150),
        }
        for c, (label, w) in heads.items():
            self.tree.heading(c, text=label)
            self.tree.column(c, width=w, anchor="center" if c not in ("name", "host", "ip", "spark") else "w")
        self.tree.tag_configure("ok", background="#d9f7d9")
        self.tree.tag_configure("slow", background="#fff3c4")
        self.tree.tag_configure("down", background="#ffc9c9")
        self.tree.tag_configure("idle", background="#ffffff")
        self.tree.pack(fill="both", expand=True, padx=8)
        self.tree.bind("<Double-1>", self._edit_timeout_dialog)
        self.menu = tk.Menu(self.root, tearoff=0)
        self.menu.add_command(label="Graph", command=self._open_graph)
        self.menu.add_command(label="Traceroute", command=self._traceroute_selected)
        self.menu.add_command(label="Timeout bodlao", command=lambda: self._edit_timeout_dialog(None))
        self.tree.bind("<Button-3>", self._row_menu)

        self.status = ttk.Label(self.root, text="Ready", padding=6, anchor="w")
        self.status.pack(fill="x")

    # ---------- host list ----------
    def _load_hosts(self):
        hosts = DEFAULT_HOSTS
        if os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, encoding="utf-8") as f:
                    hosts = json.load(f)
            except Exception:
                pass
        self.workers = [
            HostWorker(h["name"], h["host"], int(h.get("timeout_ms", DEFAULT_TIMEOUT_MS)))
            for h in hosts
        ]

    def _save_hosts(self):
        try:
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump([{"name": w.name, "host": w.host, "timeout_ms": w.timeout_ms}
                           for w in self.workers],
                          f, indent=2, ensure_ascii=False)
        except Exception as e:
            self.status.config(text=f"Save hoyni: {e}")

    def _add_host(self):
        host = self.host_entry.get().strip()
        name = self.name_entry.get().strip() or host
        if not host:
            messagebox.showwarning("IP lagbe", "IP ba host name din.")
            return
        if not re.fullmatch(r"[A-Za-z0-9.\-:]+", host):
            messagebox.showwarning("Bhul", "IP/host e shudhu letter, number, . - : chole.")
            return
        if any(w.host == host for w in self.workers):
            messagebox.showinfo("Ache", f"{host} already list e ache.")
            return
        timeout = self._read_new_timeout()
        if timeout is None:
            return
        w = HostWorker(name, host, timeout)
        self.workers.append(w)
        if self.running:
            self._start_worker(w)
        self._save_hosts()
        self.name_entry.delete(0, "end")
        self.host_entry.delete(0, "end")
        self._refresh_table()

    def _read_new_timeout(self):
        try:
            value = int(self.new_timeout.get())
        except Exception:
            value = 0
        if not 10 <= value <= 30000:
            messagebox.showwarning("Bhul timeout", "Timeout 10 theke 30000 ms er moddhe din.")
            return None
        return value

    def _set_timeout_selected(self):
        """Select kora host gulo te upore lekha timeout bosay."""
        sel = set(self.tree.selection())
        if not sel:
            messagebox.showinfo("Select korun", "Table theke ek ba ekadhik host select korun.")
            return
        timeout = self._read_new_timeout()
        if timeout is None:
            return
        for w in self.workers:
            if w.host in sel:
                w.timeout_ms = timeout
        self._save_hosts()
        self._refresh_table()

    def _edit_timeout_dialog(self, event):
        """Row e double-click korle oi host er timeout bodlano jay."""
        iid = self.tree.identify_row(event.y) if event else (self.tree.selection() or [None])[0]
        w = next((w for w in self.workers if w.host == iid), None)
        if w is None:
            return
        value = simpledialog.askinteger(
            "Timeout", f"{w.name} ({w.host}) er timeout (ms):",
            initialvalue=w.timeout_ms, minvalue=10, maxvalue=30000, parent=self.root,
        )
        if value:
            w.timeout_ms = value
            self._save_hosts()
            self._refresh_table()

    def _remove_selected(self):
        sel = set(self.tree.selection())
        if not sel:
            return
        keep = []
        for w in self.workers:
            if w.host in sel:
                w.stop_event.set()
            else:
                keep.append(w)
        self.workers = keep
        self._save_hosts()
        self._refresh_table()

    def _reset_counts(self):
        for w in self.workers:
            w.reset()
        self._refresh_table()

    # ---------- ping loop ----------
    def _toggle(self):
        if self.running:
            self.running = False
            for w in self.workers:
                w.stop_event.set()
            self.start_btn.config(text="▶ Start")
            self.status.config(text="Stopped")
        else:
            self.running = True
            for w in self.workers:
                self._start_worker(w)
            self.start_btn.config(text="■ Stop")
            self.status.config(text="Ping cholche...")
            self._tick()

    def _start_worker(self, w):
        w.stop_event = threading.Event()
        w.thread = threading.Thread(target=self._loop, args=(w,), daemon=True)
        w.thread.start()

    def _loop(self, w):
        count = 0
        while not w.stop_event.is_set():
            started = time.time()
            # Host name hole IP ber kori, protita 60 ping por abar check (IP bodlate pare)
            if not is_ip(w.host) and (w.ip is None or count % 60 == 0):
                w.ip = resolve_ip(w.host) or w.ip
            if is_ip(w.host) and count == 0:
                w.host_name = reverse_name(w.host)
            count += 1
            rtt = do_ping(w.host, w.timeout_ms)
            if w.stop_event.is_set():
                break
            w.sent += 1
            ok = rtt is not None
            w.recent.append(ok)
            del w.recent[:-20]
            w.rtts.append(rtt)
            del w.rtts[:-20]
            w.history.append((time.time(), rtt))
            try:
                need = int(self.alert_after.get())
            except Exception:
                need = 1
            if ok:
                if w.consecutive_lost:
                    self._log(f"UP    {w.name} ({w.host}) {w.consecutive_lost} ta loss er por abar reply")
                    if w.consecutive_lost >= need and self.up_sound.get():
                        self._beep("up")
                w.consecutive_lost = 0
                w.last_rtt = rtt
            else:
                w.lost += 1
                w.consecutive_lost += 1
                w.last_rtt = None
                w.last_down_at = datetime.now().strftime("%d-%b %H:%M:%S")
                self._log(f"LOSS  {w.name} ({w.host}) por por {w.consecutive_lost} ta")
                if w.consecutive_lost >= need:
                    self._beep("down")
            try:
                interval = float(self.interval.get())
            except Exception:
                interval = 1.0
            w.stop_event.wait(max(0.2, interval - (time.time() - started)))

    # Loss: ekta uchu "tuk". Thik hole: niche theke upore duita choto awaj.
    SOUNDS = {
        "down": [(1800, 250)],
        "up": [(900, 120), (1400, 180)],
    }

    def _beep(self, kind="down"):
        if self.muted.get():
            return
        now = time.time()
        if now - self.last_beep < 0.8:  # onek host ek sathe down hole beep jate jam na hoy
            return
        self.last_beep = now
        tones = self.SOUNDS[kind]
        if IS_WINDOWS:
            def play():
                for freq, ms in tones:
                    winsound.Beep(freq, ms)
            threading.Thread(target=play, daemon=True).start()
        else:
            for i in range(len(tones)):
                self.root.after(i * 200, self.root.bell)

    def _log(self, msg):
        try:
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {msg}\n")
        except Exception:
            pass

    # ---------- table ----------
    def _tick(self):
        self._refresh_table()
        if self.running:
            self.root.after(500, self._tick)

    def _refresh_table(self):
        existing = set(self.tree.get_children())
        wanted = set()
        try:
            high = int(self.high_ms.get())
        except Exception:
            high = 150
        down_count = 0
        for w in self.workers:
            wanted.add(w.host)
            if w.sent == 0:
                status, tag = "-", "idle"
            elif w.consecutive_lost:
                status, tag = "LOSS", "down"
                down_count += 1
            elif w.last_rtt is not None and w.last_rtt >= high:
                status, tag = "SLOW", "slow"
            else:
                status, tag = "OK", "ok"
            vals = (
                w.name, w.host_name or "-", w.ip or "...", w.timeout_ms, status,
                "-" if w.last_rtt is None else f"{w.last_rtt:.0f}",
                "-" if w.jitter is None else f"{w.jitter:.1f}",
                w.sparkline(),
                w.sent, w.lost, f"{w.loss_pct:.1f}%",
                f"{w.recent_loss_pct:.0f}%", w.last_down_at or "-",
            )
            if w.host in existing:
                self.tree.item(w.host, values=vals, tags=(tag,))
            else:
                self.tree.insert("", "end", iid=w.host, values=vals, tags=(tag,))
        for iid in existing - wanted:
            self.tree.delete(iid)
        if self.running:
            msg = f"Ping cholche | {len(self.workers)} ta host | Loss e ache: {down_count}"
            self.status.config(text=msg)
            self.root.title(("⚠ LOSS - " if down_count else "") + "MyNet Ping Monitor")

    # ---------- right-click ----------
    def _row_menu(self, event):
        iid = self.tree.identify_row(event.y)
        if iid:
            if iid not in self.tree.selection():
                self.tree.selection_set(iid)
            self.menu.tk_popup(event.x_root, event.y_root)

    def _selected_workers(self):
        sel = set(self.tree.selection())
        return [w for w in self.workers if w.host in sel]

    # ---------- traceroute ----------
    def _traceroute_selected(self):
        chosen = self._selected_workers()
        if not chosen:
            messagebox.showinfo("Select korun", "Table theke ekta host select korun.")
            return
        for w in chosen[:3]:
            TracerouteWindow(self.root, w)

    # ---------- graph ----------
    def _open_graph(self):
        chosen = self._selected_workers() or list(self.workers)
        if not chosen:
            return
        if len(chosen) > len(GraphWindow.COLORS):
            messagebox.showinfo(
                "Onek host",
                f"Graph e ek sathe {len(GraphWindow.COLORS)} tar beshi host porishkar dekhay na. "
                f"Prothom {len(GraphWindow.COLORS)} ta dekhacchi. Beshi dekhte host select kore Graph chapun.",
            )
        GraphWindow(self, chosen[:len(GraphWindow.COLORS)])

    def _on_close(self):
        for w in self.workers:
            w.stop_event.set()
        self.root.destroy()


class TracerouteWindow:
    """Ekta host er traceroute (Windows e tracert) chalay ar line by line dekhay."""

    def __init__(self, root, w):
        self.root = root
        self.proc = None
        self.lines = queue.Queue()
        self.win = tk.Toplevel(root)
        self.win.title(f"Traceroute: {w.name} ({w.host})")
        self.win.geometry("700x460")
        frame = ttk.Frame(self.win, padding=6)
        frame.pack(fill="both", expand=True)
        self.text = tk.Text(frame, font=("Consolas", 10), wrap="none")
        sb = ttk.Scrollbar(frame, command=self.text.yview)
        self.text.config(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.text.pack(fill="both", expand=True)
        self.win.protocol("WM_DELETE_WINDOW", self.close)

        timeout = max(200, min(w.timeout_ms, 5000))
        if IS_WINDOWS:
            cmd = ["tracert", "-d", "-h", "30", "-w", str(timeout), w.host]
        else:
            cmd = ["traceroute", "-n", "-m", "30", "-w", str(max(1, timeout // 1000)), w.host]
        self.text.insert("end", " ".join(cmd) + "\n\n")
        threading.Thread(target=self._run, args=(cmd,), daemon=True).start()
        self._poll()

    def _run(self, cmd):
        try:
            self.proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                errors="ignore", creationflags=0x08000000 if IS_WINDOWS else 0,
            )
            for line in self.proc.stdout:
                self.lines.put(line)
            self.proc.wait()
            self.lines.put("\n--- Shesh ---\n")
        except FileNotFoundError:
            self.lines.put("Traceroute command pawa jayni.\n")
        except Exception as e:
            self.lines.put(f"Error: {e}\n")

    def _poll(self):
        if not self.win.winfo_exists():
            return
        while not self.lines.empty():
            self.text.insert("end", self.lines.get())
            self.text.see("end")
        self.win.after(200, self._poll)

    def close(self):
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
        self.win.destroy()


class GraphWindow:
    """Selected host gulor latency (ms) line graph. Loss = lal dag (niche)."""

    # Categorical rong, sobsomoy ei order e (colorblind-safe palette)
    COLORS = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2"]
    LOSS = "#dc3c3d"
    INK, INK2, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
    RANGES = {"1 minute": 60, "5 minute": 300, "15 minute": 900, "1 ghonta": 3600}

    def __init__(self, app, workers):
        self.app = app
        self.workers = workers
        self.win = tk.Toplevel(app.root)
        self.win.title("Latency graph: " + ", ".join(w.name for w in workers))
        self.win.geometry("1000x480")
        self.win.configure(bg="#ffffff")

        bar = ttk.Frame(self.win, padding=6)
        bar.pack(fill="x")
        ttk.Label(bar, text="Somoy:").pack(side="left")
        self.range = tk.StringVar(value="5 minute")
        ttk.Combobox(bar, textvariable=self.range, values=list(self.RANGES), width=10,
                     state="readonly").pack(side="left", padx=4)
        self.legend = tk.Frame(bar, bg=self.win["bg"])
        self.legend.pack(side="left", padx=16)
        for i, w in enumerate(workers):
            tk.Label(self.legend, text="━━", fg=self.COLORS[i], bg="#ffffff").pack(side="left")
            tk.Label(self.legend, text=w.name + "   ", fg=self.INK2, bg="#ffffff").pack(side="left")
        tk.Label(self.legend, text="▮", fg=self.LOSS, bg="#ffffff").pack(side="left")
        tk.Label(self.legend, text="Loss", fg=self.INK2, bg="#ffffff").pack(side="left")

        self.canvas = tk.Canvas(self.win, bg="#ffffff", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True, padx=6, pady=(0, 6))
        self.canvas.bind("<Motion>", self._hover)
        self.canvas.bind("<Leave>", lambda e: self.canvas.delete("hover"))
        self.mouse_x = None
        self._draw_loop()

    def _geometry(self):
        W = max(300, self.canvas.winfo_width())
        H = max(200, self.canvas.winfo_height())
        left, right, top, bottom = 56, 40, 12, 30
        return W, H, left, W - right, top, H - bottom

    def _draw_loop(self):
        if not self.win.winfo_exists():
            return
        self._draw()
        self.win.after(1000, self._draw_loop)

    def _draw(self):
        c = self.canvas
        c.delete("all")
        W, H, x0, x1, y0, y1 = self._geometry()
        span = self.RANGES.get(self.range.get(), 300)
        now = time.time()
        start = now - span
        series = [[(t, v) for t, v in list(w.history) if t >= start] for w in self.workers]

        good = [v for pts in series for _, v in pts if v is not None]
        top = max(good, default=0)
        step = next((s for s in (5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000, 5000)
                     if top / s <= 5), 10000)
        ymax = max(step * 5 if top == 0 else step * (int(top // step) + 1), step)
        lane = 8  # protita host er loss er jonno niche alada sari
        loss_band = lane * len(self.workers) + 6
        plot_y1 = y1 - loss_band

        def X(t):
            return x0 + (t - start) / span * (x1 - x0)

        def Y(v):
            return plot_y1 - v / ymax * (plot_y1 - y0)

        # grid + y axis
        v = 0
        while v <= ymax:
            y = Y(v)
            c.create_line(x0, y, x1, y, fill=self.GRID if v else self.AXIS)
            c.create_text(x0 - 6, y, text=f"{v:g}", anchor="e", fill=self.INK2, font=("Segoe UI", 9))
            v += step
        c.create_text(14, (y0 + plot_y1) / 2, text="ms", fill=self.INK2, font=("Segoe UI", 9))

        # x axis: somoy
        ticks = 6
        for i in range(ticks + 1):
            t = start + span * i / ticks
            c.create_text(X(t), y1 + 12, text=datetime.fromtimestamp(t).strftime("%H:%M:%S"),
                          fill=self.INK2, font=("Segoe UI", 9))

        # loss dag: protita host er nijer sari, sarir shuru te host er rong
        for i, pts in enumerate(series):
            ly0 = plot_y1 + 6 + i * lane
            c.create_rectangle(x0 - 10, ly0 + 1, x0 - 4, ly0 + lane - 2,
                               fill=self.COLORS[i], outline="")
            for t, val in pts:
                if val is None:
                    x = X(t)
                    c.create_rectangle(x - 2, ly0 + 1, x + 2, ly0 + lane - 2, fill=self.LOSS, outline="")

        # line: loss e line bhenge jay
        for i, pts in enumerate(series):
            seg = []
            for t, val in pts + [(None, None)]:
                if val is None:
                    if len(seg) >= 4:
                        c.create_line(*seg, fill=self.COLORS[i], width=2)
                    elif len(seg) == 2:
                        c.create_oval(seg[0] - 2, seg[1] - 2, seg[0] + 2, seg[1] + 2,
                                      fill=self.COLORS[i], outline="")
                    seg = []
                else:
                    seg += [X(t), Y(val)]

        self._series, self._X, self._start, self._span = series, X, start, span
        if self.mouse_x is not None:
            self._draw_hover()

    def _hover(self, event):
        self.mouse_x = event.x
        self._draw_hover()

    def _draw_hover(self):
        c = self.canvas
        c.delete("hover")
        W, H, x0, x1, y0, y1 = self._geometry()
        x = self.mouse_x
        if x is None or not x0 <= x <= x1:
            return
        t = self._start + (x - x0) / (x1 - x0) * self._span
        c.create_line(x, y0, x, y1, fill=self.AXIS, dash=(3, 3), tags="hover")
        lines = [datetime.fromtimestamp(t).strftime("%H:%M:%S")]
        for i, pts in enumerate(self._series):
            near = min(pts, key=lambda p: abs(p[0] - t), default=None)
            if near is None or abs(near[0] - t) > max(3, self._span / 200):
                text = "-"
            else:
                text = "LOSS" if near[1] is None else f"{near[1]:.0f} ms"
            lines.append(f"{self.workers[i].name}: {text}")
        label = "\n".join(lines)
        tx = x + 10 if x < (x0 + x1) / 2 else x - 10
        anchor = "nw" if x < (x0 + x1) / 2 else "ne"
        item = c.create_text(tx, y0 + 6, text=label, anchor=anchor, fill=self.INK,
                             font=("Segoe UI", 9), tags="hover")
        bx = c.bbox(item)
        bg = c.create_rectangle(bx[0] - 6, bx[1] - 4, bx[2] + 6, bx[3] + 4,
                                fill="#ffffff", outline=self.AXIS, tags="hover")
        c.tag_lower(bg, item)


if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()
