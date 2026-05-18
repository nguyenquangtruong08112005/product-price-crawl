from __future__ import annotations

import os
from dataclasses import dataclass

try:
    import psutil
except ImportError:  # pragma: no cover - optional runtime dependency fallback
    psutil = None  # type: ignore[assignment]


@dataclass(frozen=True, slots=True)
class ResourceSnapshot:
    process_cpu_percent: float
    process_memory_mb: float
    system_cpu_percent: float
    system_memory_percent: float
    process_count: int

    def label(self) -> str:
        return (
            f"Tài nguyên: app+browser CPU {self.process_cpu_percent:.0f}% | "
            f"RAM {self.process_memory_mb:.0f} MB | "
            f"Máy CPU {self.system_cpu_percent:.0f}% | "
            f"RAM {self.system_memory_percent:.0f}% | "
            f"process {self.process_count}"
        )

    def user_status(self) -> str:
        if self.process_memory_mb > 2048:
            return "Trình duyệt dùng nhiều RAM, cân nhắc dừng và chạy batch nhỏ hơn"
        if self.system_cpu_percent > 85 or self.process_cpu_percent > 85:
            return "Máy đang tải cao, nên giảm tốc độ cào"
        return "Tốc độ ổn định"

    def detail_lines(self) -> list[str]:
        return [
            f"App + browser CPU: {self.process_cpu_percent:.0f}%",
            f"App + browser RAM: {self.process_memory_mb:.0f} MB",
            f"Máy CPU: {self.system_cpu_percent:.0f}%",
            f"Máy RAM: {self.system_memory_percent:.0f}%",
            f"Số process liên quan: {self.process_count}",
        ]


def resource_user_status(snapshot: ResourceSnapshot | None) -> str:
    if snapshot is None:
        return "Hiệu năng: chưa có dữ liệu chi tiết"
    return snapshot.user_status()


def resource_detail_text(snapshot: ResourceSnapshot | None) -> str:
    if snapshot is None:
        return "Chưa có dữ liệu hiệu năng. Cài psutil để xem CPU/RAM chi tiết."
    return "\n".join(snapshot.detail_lines())


class ResourceMonitor:
    """Monitor the app process plus child browser processes."""

    def __init__(self) -> None:
        self.available = psutil is not None
        self._process = psutil.Process(os.getpid()) if psutil is not None else None
        if self._process is not None:
            self._prime_cpu_counters()

    def sample(self) -> ResourceSnapshot | None:
        if psutil is None or self._process is None:
            return None

        processes = self._live_processes()
        cpu = 0.0
        memory = 0
        for process in processes:
            try:
                cpu += process.cpu_percent(interval=None)
                memory += process.memory_info().rss
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue

        return ResourceSnapshot(
            process_cpu_percent=cpu,
            process_memory_mb=memory / (1024 * 1024),
            system_cpu_percent=psutil.cpu_percent(interval=None),
            system_memory_percent=psutil.virtual_memory().percent,
            process_count=len(processes),
        )

    def _prime_cpu_counters(self) -> None:
        for process in self._live_processes():
            try:
                process.cpu_percent(interval=None)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        psutil.cpu_percent(interval=None)

    def _live_processes(self):
        if self._process is None:
            return []
        try:
            children = self._process.children(recursive=True)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            children = []
        return [self._process, *children]
