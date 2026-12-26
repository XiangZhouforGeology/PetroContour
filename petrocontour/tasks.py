"""Single-flight desktop analysis. Only the GUI thread may adopt a result."""

from collections import deque
from dataclasses import dataclass
from datetime import datetime
from threading import Event
from time import perf_counter, sleep

from PySide6.QtCore import QObject, QEventLoop, QThread, QThreadPool, QTimer, Qt, Signal, Slot
from PySide6.QtWidgets import QApplication, QMessageBox

from .core import SegmentationLimitError
from .progress import Cancelled, listening


class Worker(QThread):
    progress = Signal(str, int, int)

    def __init__(self, work):
        super().__init__()
        self.work = work
        self.result = self.error = None
        self.stop = Event()
        self._last = "", 0.
        self._yielded = perf_counter()

    def _report(self, stage, done=0, total=0):
        if self.stop.is_set():
            raise Cancelled
        now = perf_counter()
        if total > 4096 and now - self._yielded >= .03:
            # Large runs create many Qt value objects. Release the GIL between
            # chunks so the GUI can dispatch pending paint and input events.
            sleep(.001)
            self._yielded = now
        if self._last[0] != stage or now - self._last[1] >= .07:
            self._last = stage, now
            self.progress.emit(stage, done, total)

    def run(self):
        try:
            with listening(self._report):
                self.result = self.work()
        except Cancelled:
            self.stop.set()
        except SegmentationLimitError:
            self.error = "分割像素过于零散，请增加去噪、调整灰度或缩小分析区。"
        except MemoryError as error:
            self.error = str(error) or "可用内存不足。已保留当前工程，请释放内存或缩小分析区。"
        except Exception as error:
            self.error = str(error) or type(error).__name__
        finally:
            self.work = None


@dataclass(frozen=True)
class TaskRecord:
    time: str
    title: str
    specimen: str
    status: str
    seconds: float
    detail: str


class TaskRunner(QObject):
    """One active snapshot per window. History never retains images or results."""

    progress = Signal(str, int, int)
    changed = Signal()
    finished = Signal()

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.worker = None
        self.records = deque(maxlen=80)
        self.close_pending = False
        self.title = self.specimen = ""
        self.start_time = 0.
        self._accept = self._current = None
        self._handoff = QTimer(self, singleShot=True, interval=80)
        self._handoff.timeout.connect(self._deliver)
        self._cleanup_pool = None

    def retire_buffers(self, buffers):
        """Drop large immutable vector and pixel buffers without blocking the new viewport."""
        if self._cleanup_pool is None:
            self._cleanup_pool = QThreadPool(self)
            self._cleanup_pool.setMaxThreadCount(1)
            self._cleanup_pool.setExpiryTimeout(1500)

        def release():
            while buffers:
                del buffers[-1024:]
                sleep(0)

        self._cleanup_pool.start(release)

    def drain_buffers(self):
        if self._cleanup_pool is not None:
            self._cleanup_pool.waitForDone()

    @property
    def active(self):
        return self.worker is not None

    def remember(self, title, specimen, status, seconds, detail):
        self.records.appendleft(TaskRecord(datetime.now().strftime("%H:%M:%S"), title, specimen,
                                            status, seconds, detail))
        self.changed.emit()

    def cancel(self):
        if self.worker:
            self.worker.stop.set()
            self.progress.emit("正在取消，当前工程保持不变", 0, 0)

    def submit(self, title, work, current, accept, *, background):
        if self.active:
            self.owner.notice("已有计算在运行。请等待完成或取消当前任务。")
            return False
        self._current, self._accept = current, accept
        self.title = title
        self.specimen = self.owner.project.specimen or self.owner.project.image_path.name
        self.start_time = perf_counter()
        self.worker = worker = Worker(work)
        self._background = background
        self._applied = False
        worker.progress.connect(self._progress, Qt.ConnectionType.QueuedConnection)
        worker.finished.connect(self._done, Qt.ConnectionType.QueuedConnection)
        loop = None
        if not background:
            # Python callers and small jobs need a return value. Process events
            # while they wait, without turning the workbench into a modal dialog.
            loop = QEventLoop()
            self.finished.connect(loop.quit)
        self.changed.emit()
        self.progress.emit(title, 0, 0)
        worker.start()
        if loop is not None:
            loop.exec()
            self.finished.disconnect(loop.quit)
            return self._applied
        return True

    @Slot(str, int, int)
    def _progress(self, stage, done, total):
        if self.worker is self.sender() and not self.worker.stop.is_set():
            self.progress.emit(stage, done, total)

    @Slot()
    def _done(self):
        worker = self.worker
        if worker is None or worker is not self.sender():
            return
        worker.wait()
        self._deliver()

    @Slot()
    def _deliver(self):
        worker = self.worker
        if worker is None:
            return
        # A modal edit may still refer to pre-segmentation grains. Let it
        # commit or cancel, then validate the snapshot against the result.
        if self._background and not worker.stop.is_set() and QApplication.activeModalWidget() is not None:
            if not self._handoff.isActive():
                self.progress.emit("等待当前对话框关闭", 0, 0)
                self._handoff.start()
            return
        error = None
        status, detail = "已取消", "已取消计算，当前工程保持不变。"
        try:
            if not worker.stop.is_set():
                if not self._current():
                    status, detail = "已丢弃", "工程已更新，本次计算未覆盖当前修订。"
                elif worker.error is not None:
                    status, detail, error = "未完成", worker.error, worker.error
                else:
                    detail = self._accept(worker.result)
                    status = "已完成"
                    self._applied = True
        except Exception as exc:
            status, detail = "未完成", str(exc) or type(exc).__name__
            error = detail
        finally:
            worker.result = None
            self.worker = self._accept = self._current = None
            worker.deleteLater()
            self.remember(self.title, self.specimen, status, perf_counter()-self.start_time, detail)
            self.owner.notice(detail)
            self.finished.emit()
        if self.close_pending:
            self.close_pending = False
            QTimer.singleShot(0, self.owner.close)
        elif error is not None:
            QMessageBox.warning(self.owner, "操作未完成", error)
