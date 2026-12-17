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
import threading
import time
import tkinter as tk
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

    def reset(self):
        self.sent = self.lost = self.consecutive_lost = 0
        self.recent.clear()
        self.last_rtt = None


class App:
    def __init__(self, root):
        self.root = root
        root.title("MyNet Ping Monitor")
        root.geometry("1100x520")
        root.minsize(820, 400)

        self.workers = []
        self.running = False
        self.muted = tk.BooleanVar(value=False)
        self.interval = tk.DoubleVar(value=1.0)
        self.new_timeout = tk.IntVar(value=DEFAULT_TIMEOUT_MS)
        self.alert_after = tk.IntVar(value=1)
        self.high_ms = tk.IntVar(value=150)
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
        ttk.Spinbox(top, from_=200, to=10000, increment=100, width=6,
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

        self.start_btn = ttk.Button(opts, text="▶ Start", command=self._toggle)
        self.start_btn.pack(side="right")

        cols = ("name", "host", "ip", "timeout", "status", "rtt", "sent", "lost", "loss", "recent", "down")
        self.tree = ttk.Treeview(self.root, columns=cols, show="headings")
        heads = {
            "name": ("Name", 140), "host": ("Host", 150), "ip": ("IP", 120), "timeout": ("Timeout ms", 90), "status": ("Status", 90),
            "rtt": ("Last ms", 70), "sent": ("Sent", 60), "lost": ("Lost", 60),
            "loss": ("Loss %", 70), "recent": ("Sesh 20 te loss", 110),
            "down": ("Sesh loss somoy", 150),
        }
        for c, (label, w) in heads.items():
            self.tree.heading(c, text=label)
            self.tree.column(c, width=w, anchor="center" if c not in ("name", "host", "ip") else "w")
        self.tree.tag_configure("ok", background="#d9f7d9")
        self.tree.tag_configure("slow", background="#fff3c4")
        self.tree.tag_configure("down", background="#ffc9c9")
        self.tree.tag_configure("idle", background="#ffffff")
        self.tree.pack(fill="both", expand=True, padx=8)
        self.tree.bind("<Double-1>", self._edit_timeout_dialog)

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
        if not 100 <= value <= 30000:
            messagebox.showwarning("Bhul timeout", "Timeout 100 theke 30000 ms er moddhe din.")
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
        iid = self.tree.identify_row(event.y)
        w = next((w for w in self.workers if w.host == iid), None)
        if w is None:
            return
        value = simpledialog.askinteger(
            "Timeout", f"{w.name} ({w.host}) er timeout (ms):",
            initialvalue=w.timeout_ms, minvalue=100, maxvalue=30000, parent=self.root,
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
            if ok:
                if w.consecutive_lost:
                    self._log(f"UP    {w.name} ({w.host}) {w.consecutive_lost} ta loss er por abar reply")
                w.consecutive_lost = 0
                w.last_rtt = rtt
            else:
                w.lost += 1
                w.consecutive_lost += 1
                w.last_rtt = None
                w.last_down_at = datetime.now().strftime("%d-%b %H:%M:%S")
                self._log(f"LOSS  {w.name} ({w.host}) por por {w.consecutive_lost} ta")
                try:
                    need = int(self.alert_after.get())
                except Exception:
                    need = 1
                if w.consecutive_lost >= need:
                    self._beep()
            try:
                interval = float(self.interval.get())
            except Exception:
                interval = 1.0
            w.stop_event.wait(max(0.2, interval - (time.time() - started)))

    def _beep(self):
        if self.muted.get():
            return
        now = time.time()
        if now - self.last_beep < 0.8:  # onek host ek sathe down hole beep jate jam na hoy
            return
        self.last_beep = now
        if IS_WINDOWS:
            threading.Thread(target=lambda: winsound.Beep(1800, 250), daemon=True).start()
        else:
            self.root.after(0, self.root.bell)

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

    def _on_close(self):
        for w in self.workers:
            w.stop_event.set()
        self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()
