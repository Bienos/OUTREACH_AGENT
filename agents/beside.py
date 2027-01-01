"""Work that takes hours and that nobody waits for, such as photos and logos. It goes on beside the other steps of the run and ends with it, so that the next hourly run starts on time.
It has its own line to the database. When it breaks, the run goes on."""
import threading
import time

from . import store


class Beside:
    def __init__(self, name: str, where: str, work):
        """work(db, more): does a little at a time, as long as more() says yes. -> what it did"""
        self.name, self.over = name, threading.Event()
        self.thread = threading.Thread(target=self._go, args=(where, work), daemon=True)
        self.thread.start()

    def _go(self, where, work):
        try:
            db = store.connect(where)
            try:
                print(f"{self.name:<8}", "beside", work(db, lambda: not self.over.is_set()), flush=True)
            finally:
                db.close()
        except Exception as e:
            print(f"{self.name:<8}", "beside failed:", type(e).__name__, str(e)[:200], flush=True)

    def finish(self, until: float):
        """until: a moment of time.monotonic(). Then it ends with what it has in hand."""
        self.thread.join(max(0, until - time.monotonic()))
        self.over.set()
        self.thread.join()
