"""watcher.py — FSEvents 事件驅動：watchdog 監看 Messages DB 變動，喚醒主迴圈。

Messages 開 WAL 模式，新訊息先寫進 chat.db-wal，所以監看
~/Library/Messages/ 目錄下 chat.db* 的變動事件。
handler 只做一件事：threading.Event.set()（天然 debounce）。

注意：macOS FSEvents 可能把多個檔案變動合併成「目錄層級」的粗粒度事件，
所以目錄事件也要喚醒（喚醒很便宜，去重靠 ROWID 游標）。
另外預設同時啟一個 kqueue 備援 observer，防 FSEvents 在受保護目錄下漏事件。
"""

import os

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from utils import log

WATCHED_PREFIX = "chat.db"   # chat.db / chat.db-wal / chat.db-shm


class MessagesDBEventHandler(FileSystemEventHandler):
    def __init__(self, wake_event, debug=False):
        super().__init__()
        self.wake_event = wake_event
        self.debug = debug

    def on_any_event(self, event):
        src = os.path.basename(getattr(event, "src_path", "") or "")
        dest = os.path.basename(getattr(event, "dest_path", "") or "")
        # 目錄事件 = FSEvents 合併回報，寧可多醒一次也不能漏。
        if (
            getattr(event, "is_directory", False)
            or src.startswith(WATCHED_PREFIX)
            or dest.startswith(WATCHED_PREFIX)
        ):
            if self.debug:
                log(f"watcher 事件：{event.event_type} {src or dest or '(dir)'}")
            self.wake_event.set()


def start_watcher(wake_event, watch_dir=None):
    """啟動 observer（非遞迴），回傳 observer list 供關閉時 stop/join。

    WATCHER_DEBUG=1 印出每個收到的事件；WATCHER_KQUEUE=0 停用 kqueue 備援。
    """
    watch_dir = watch_dir or os.path.expanduser("~/Library/Messages")
    debug = os.getenv("WATCHER_DEBUG", "0") == "1"
    handler = MessagesDBEventHandler(wake_event, debug=debug)
    observers = []

    observer = Observer()   # macOS 上是 FSEvents
    observer.schedule(handler, watch_dir, recursive=False)
    observer.daemon = True
    observer.start()
    observers.append(observer)

    if os.getenv("WATCHER_KQUEUE", "1") == "1":
        try:
            from watchdog.observers.kqueue import KqueueObserver

            kqueue_observer = KqueueObserver()
            kqueue_observer.schedule(handler, watch_dir, recursive=False)
            kqueue_observer.daemon = True
            kqueue_observer.start()
            observers.append(kqueue_observer)
        except Exception as e:
            log(f"kqueue 備援啟動失敗（僅用 FSEvents）：{e}")

    return observers


def stop_watcher(observers):
    for observer in observers:
        try:
            observer.stop()
            observer.join(timeout=5)
        except Exception:
            pass
