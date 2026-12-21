"""System Monitor reale: psutil + nvidia-smi. Mai valori inventati."""
from __future__ import annotations
import platform, shutil, subprocess, time
from typing import Any
import psutil

def gpu_status() -> dict[str, Any]:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return {"available": False, "reason": "nvidia-smi non trovato su questa macchina."}
    try:
        out = subprocess.run([exe, "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw",
                              "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=8)
        if out.returncode != 0:
            return {"available": False, "reason": (out.stderr or out.stdout).strip()[:300]}
        parts = [p.strip() for p in out.stdout.strip().splitlines()[0].split(",")]
        def num(i):
            try: return float(parts[i])
            except Exception: return None
        return {"available": True, "name": parts[0], "util_percent": num(1),
                "vram_used_mb": num(2), "vram_total_mb": num(3), "temp_c": num(4), "power_w": num(5)}
    except Exception as exc:
        return {"available": False, "reason": str(exc)}

def system_snapshot(top_processes: int = 8) -> dict[str, Any]:
    vm = psutil.virtual_memory(); swap = psutil.swap_memory()
    disks = []
    for part in psutil.disk_partitions(all=False):
        try:
            u = psutil.disk_usage(part.mountpoint)
            disks.append({"mount": part.mountpoint, "total_gb": round(u.total/1e9,1),
                          "used_gb": round(u.used/1e9,1), "percent": u.percent})
        except Exception: continue
    procs = []
    for p in psutil.process_iter(["pid","name","cpu_percent","memory_percent"]):
        try: procs.append(p.info)
        except Exception: continue
    procs.sort(key=lambda x: (x.get("memory_percent") or 0), reverse=True)
    temps: dict[str, Any] = {}
    try:
        raw = psutil.sensors_temperatures()  # type: ignore[attr-defined]
        temps = {k: [{"label": e.label, "current_c": e.current} for e in v] for k, v in raw.items()}
    except Exception:
        temps = {"available": False, "reason": "Sensori temperatura non esposti da questo sistema operativo."}
    return {
        "ts": time.time(), "platform": platform.platform(), "python": platform.python_version(),
        "cpu": {"percent": psutil.cpu_percent(interval=0.1), "per_core": psutil.cpu_percent(interval=None, percpu=True),
                "cores_physical": psutil.cpu_count(logical=False), "cores_logical": psutil.cpu_count(logical=True),
                "freq_mhz": (psutil.cpu_freq().current if psutil.cpu_freq() else None)},
        "ram": {"total_gb": round(vm.total/1e9,2), "used_gb": round(vm.used/1e9,2),
                "available_gb": round(vm.available/1e9,2), "percent": vm.percent},
        "swap": {"total_gb": round(swap.total/1e9,2), "percent": swap.percent},
        "disks": disks, "gpu": gpu_status(), "temperatures": temps,
        "boot_time": psutil.boot_time(), "uptime_seconds": round(time.time()-psutil.boot_time()),
        "top_processes_by_ram": procs[:top_processes],
    }

def spoken_summary(snap: dict[str, Any] | None = None) -> str:
    s = snap or system_snapshot()
    gpu = s["gpu"]
    gpu_txt = (f" GPU {gpu['name']} al {gpu['util_percent']:.0f}%, VRAM {gpu['vram_used_mb']:.0f} su {gpu['vram_total_mb']:.0f} MB."
               if gpu.get("available") else " GPU non rilevabile da qui.")
    return (f"Tutti i sistemi principali risultano operativi, signore. CPU al {s['cpu']['percent']:.0f}%, "
            f"memoria al {s['ram']['percent']:.0f}% ({s['ram']['used_gb']} su {s['ram']['total_gb']} GB).{gpu_txt}")
