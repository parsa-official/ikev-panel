"""Server numbers for the dashboard, read straight from /proc (no root, no psutil).

CPU % and network speed need two samples: the previous one is kept in memory in this process.
These numbers are for the whole machine, not only for the VPN.
"""
from __future__ import annotations

import os
import threading
import time

_lock = threading.Lock()
_prev = {}  # {"t": monotonic, "cpu": (busy, total), "net": (rx, tx, iface)}
_last = {"t": 0.0, "data": None, "cpu": 0.0, "rx": 0.0, "tx": 0.0}
PROC = "/proc"


def _read(name):
    with open(os.path.join(PROC, name), "r", encoding="utf-8", errors="replace") as fh:
        return fh.read()


def read_cpu():
    """(busy jiffies, total jiffies) from the aggregate cpu line."""
    parts = [int(x) for x in _read("stat").splitlines()[0].split()[1:]]
    idle = parts[3] + (parts[4] if len(parts) > 4 else 0)  # idle + iowait
    total = sum(parts[:8])  # user nice system idle iowait irq softirq steal
    return total - idle, total


def read_meminfo():
    info = {}
    for line in _read("meminfo").splitlines():
        key, _, rest = line.partition(":")
        try:
            info[key] = int(rest.split()[0]) * 1024
        except (ValueError, IndexError):
            pass
    return info


def default_iface():
    """Interface of the default route (destination 00000000)."""
    try:
        for line in _read("net/route").splitlines()[1:]:
            cols = line.split()
            if len(cols) > 7 and cols[1] == "00000000" and int(cols[7], 16) == 0:
                return cols[0]
    except OSError:
        pass
    return ""


def read_net(iface):
    """(rx bytes, tx bytes) of one interface since boot."""
    for line in _read("net/dev").splitlines()[2:]:
        name, _, rest = line.partition(":")
        if name.strip() == iface:
            cols = rest.split()
            return int(cols[0]), int(cols[8])
    return 0, 0


def listening_ports():
    """TCP ports something is listening on (any address)."""
    ports = set()
    for name in ("net/tcp", "net/tcp6"):
        try:
            lines = _read(name).splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            cols = line.split()
            if len(cols) > 3 and cols[3] == "0A":
                try:
                    ports.add(int(cols[1].rsplit(":", 1)[1], 16))
                except (ValueError, IndexError):
                    pass
    return ports


def _pct(used, total):
    return round(used * 100.0 / total, 1) if total else 0.0


def snapshot(max_age=1.0):
    """All numbers at once. Calls closer together than max_age seconds reuse the previous answer."""
    with _lock:
        now = time.monotonic()
        if _last["data"] is not None and now - _last["t"] < max_age:
            return _last["data"]

        cpu = read_cpu()
        iface = default_iface()
        net = read_net(iface) if iface else (0, 0)
        if not _prev:  # first call in this process: take a short second sample so there is a delta
            _prev.update({"t": now, "cpu": cpu, "net": (net[0], net[1], iface)})
            time.sleep(0.25)
            now = time.monotonic()
            cpu = read_cpu()
            net = read_net(iface) if iface else (0, 0)

        dt = now - _prev["t"]
        if dt >= 0.2:
            busy = cpu[0] - _prev["cpu"][0]
            total = cpu[1] - _prev["cpu"][1]
            _last["cpu"] = _pct(busy, total)
            if _prev["net"][2] == iface:
                _last["rx"] = max(0.0, (net[0] - _prev["net"][0]) / dt)
                _last["tx"] = max(0.0, (net[1] - _prev["net"][1]) / dt)
            _prev.update({"t": now, "cpu": cpu, "net": (net[0], net[1], iface)})

        mem = read_meminfo()
        mem_total = mem.get("MemTotal", 0)
        mem_used = mem_total - mem.get("MemAvailable", mem.get("MemFree", 0))
        swap_total = mem.get("SwapTotal", 0)
        swap_used = swap_total - mem.get("SwapFree", 0)
        try:
            st = os.statvfs("/")
            disk_total = st.f_blocks * st.f_frsize
            disk_used = disk_total - st.f_bavail * st.f_frsize
        except OSError:
            disk_total = disk_used = 0
        try:
            load = tuple(float(x) for x in _read("loadavg").split()[:3])
        except (OSError, ValueError):
            load = (0.0, 0.0, 0.0)
        try:
            uptime = int(float(_read("uptime").split()[0]))
        except (OSError, ValueError, IndexError):
            uptime = 0

        data = {
            "cpu_percent": _last["cpu"],
            "cpu_cores": os.cpu_count() or 1,
            "mem_used": mem_used, "mem_total": mem_total, "mem_percent": _pct(mem_used, mem_total),
            "swap_used": swap_used, "swap_total": swap_total, "swap_percent": _pct(swap_used, swap_total),
            "disk_used": disk_used, "disk_total": disk_total, "disk_percent": _pct(disk_used, disk_total),
            "load1": load[0], "load5": load[1], "load15": load[2],
            "uptime": uptime,
            "iface": iface, "rx_speed": _last["rx"], "tx_speed": _last["tx"], "rx_total": net[0], "tx_total": net[1],
        }
        _last.update({"t": now, "data": data})
        return data


def level(percent):
    """Colour class for a gauge."""
    return "bad" if percent >= 90 else ("warn" if percent >= 70 else "ok")
