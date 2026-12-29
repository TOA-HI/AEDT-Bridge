"""Local sampling only. Silence and stale telemetry never stop a solver."""
import math
import re
import threading
import time
import os

from .diagnostics import _category
from .supervisor import append, read, utc, write

try:
    import psutil
except ImportError:
    psutil = None


def _usage(folder):
    if psutil is None:
        return {}
    try:
        info = read(folder / "process.pid.json")
        parent = psutil.Process(info["pid"])
        if abs(parent.create_time() - info["started"]) > 10:
            return {}
        processes = [parent] + parent.children(recursive=True)
        cpu = memory = io = 0
        for proc in processes:
            t = proc.cpu_times()
            cpu += t.user + t.system
            memory += proc.memory_info().rss
            if hasattr(proc, "io_counters"):
                counts = proc.io_counters()
                io += counts.read_bytes + counts.write_bytes
        return dict(pid=parent.pid, cpu_s=round(cpu, 3), rss_bytes=memory, io_bytes=io)
    except (OSError, ValueError, KeyError, psutil.Error):
        return {}


def health(quiet_age, quiet_s, busy, idle_age):
    if quiet_age < quiet_s:
        return "active"
    if busy:
        return "computing"
    if idle_age is not None and idle_age >= quiet_s * 2:
        return "suspected_stall"
    return "quiet"


def progress(line):
    if "[CONVERGE]" in line:
        data = {}
        for key, label in (("pass", "Pass Number"), ("elements", "Solved Elements"),
                           ("max_delta_pct", "Max Delta Freq. %")):
            match = re.search(re.escape(label) + r":\s*([0-9.eE+-]+)", line)
            if match:
                try:
                    n = float(match[1])
                    if math.isfinite(n):
                        data[key] = n if key == "max_delta_pct" else int(n)
                except ValueError:
                    pass
        return data
    if "[progress:" in line.lower():
        match = re.search(r"Adaptive Pass\s*#(\d+)", line, re.I)
        return {"message": line.strip()[:320], "active_pass": int(match[1]) if match else None}
    return {}


class Monitor:
    def __init__(self, root, spec):
        self.root, self.spec = root, spec
        self.interval = spec["interval_s"]
        self.start = self.activity = time.monotonic()
        self.key = self.idle = None
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._watch, daemon=True)
        self.alerts = set()
        self.previous = {}
        self.latest = {}
        self.samples = 0
        self.last_health = None
        self.peak_rss = 0
        self.stages = []
        self.deltas = []

    def _watch(self):
        while not self.stop.wait(self.interval):
            try:
                self.sample()
            except Exception as exc:
                self.alerts.add("telemetry_error")
                print("Monitoring error", repr(exc), flush=True)

    def _tail(self, folder, now):
        log = folder / "process.log"
        if not log.is_file():
            return
        size = log.stat().st_size
        if size < self.offset:
            self.offset = 0
        if size != self.offset:
            self.activity = now
            with log.open("rb") as stream:
                stream.seek(self.offset)
                data = stream.read(1024 * 1024)
                end = data.rfind(b"\n") + 1
                if not end and len(data) < 1024 * 1024:
                    return
                self.offset += end or len(data)
                for line in data[:end or None].decode("utf-8", "replace").splitlines():
                    update = progress(line)
                    if "pass" in update:
                        append(self.root / "telemetry.jsonl", dict(time=utc(), stage=self.key, **update))
                        update["last_completed_pass"] = update.pop("pass")
                        self.latest.pop("active_pass", None)
                        self.latest.pop("message", None)
                        if "max_delta_pct" in update:
                            self.deltas = (self.deltas + [update["max_delta_pct"]])[-3:]
                            if len(self.deltas) == 3:
                                a, b, c = self.deltas
                                update["delta_trend"] = ("falling" if a > b > c else
                                                         "rising" if a < b < c else "mixed")
                                if a < b < c:
                                    self.alerts.add("rising_delta")
                    if update:
                        self.latest.update(update)
                    category = _category(line)
                    if category:
                        self.alerts.add(category)

    def sample(self):
        now = time.monotonic()
        run = self.root / "run"
        state = read(run / "result.json", {})
        stage = state.get("stage", "starting")
        key = f"{stage}-{state.get('attempt', 1)}"
        if self.key != key:
            self.key, self.activity, self.offset = key, now, 0
            self.latest, self.previous, self.idle = {}, {}, None
            self.deltas = []
            self.stages.append({"stage": stage, "first_seen_s": round(now - self.start, 2)})
        usage = {}
        if self.spec["origin"] == "live":
            folder = run / "processes" / key
            self._tail(folder, now)
            usage = _usage(folder)
            self.peak_rss = max(self.peak_rss, usage.get("rss_bytes", 0))
        comparable = usage and self.previous and usage["pid"] == self.previous["pid"]
        busy = bool(comparable and any(usage[k] != self.previous[k] for k in ("cpu_s", "io_bytes")))
        if not comparable or busy:
            self.idle = None
        elif self.idle is None:
            self.idle = now
        self.previous = usage
        silence = now - self.activity
        label = health(silence, self.spec["quiet_s"], busy,
                       None if self.idle is None else now - self.idle)
        if label == "suspected_stall":
            self.alerts.add(label)
        self.samples += 1
        beat = dict(updated=utc(), worker_pid=os.getpid(), sequence=self.samples,
                    elapsed_s=round(now - self.start, 2), stage=stage, health=label,
                    quiet_for_s=round(silence, 2), resources=usage, progress=self.latest,
                    alerts=sorted(self.alerts))
        if "job_id" in self.spec:
            beat["job_id"] = self.spec["job_id"]
        write(self.root / "heartbeat.json", beat)
        append(self.root / "telemetry.jsonl", beat)
        if label != self.last_health:
            append(self.root / "events.jsonl", dict(time=utc(), event="health", health=label))
            self.last_health = label

    def begin(self):
        self.sample()
        self.thread.start()

    def end(self):
        self.stop.set()
        self.thread.join()
