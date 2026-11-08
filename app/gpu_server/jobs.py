"""GPU 작업 줄 — GPU 는 한 번에 한 작업. 판독(0)이 학습 · 검증(1)보다 먼저.

작업은 메모리에만 있다(서버를 다시 켜면 사라짐 → PC 는 작업이 없어졌으면 그 영상을 다시 보낸다).
"""
import itertools, queue, threading, time, traceback, uuid


class Canceled(Exception):
    pass


class JobQueue:
    def __init__(self, keep_min=120):
        self.q = queue.PriorityQueue()
        self.jobs = {}
        self.lock = threading.Lock()
        self.seq = itertools.count()
        self.keep = keep_min * 60
        self.running = None
        t = threading.Thread(target=self._loop, daemon=True, name="gpu-worker")
        t.start()

    def submit(self, kind, fn, prio=0, meta=None):
        jid = uuid.uuid4().hex[:16]
        job = {"id": jid, "kind": kind, "status": "queued", "progress": 0, "total": 0,
               "result": None, "error": None, "created": time.time(), "started": None,
               "finished": None, "cancel": False, "meta": meta or {}, "_ev": threading.Event()}
        with self.lock:
            self.jobs[jid] = job
        self.q.put((prio, next(self.seq), jid, fn))
        self._gc()
        return job

    def run_sync(self, kind, fn, timeout=90):
        """짧은 작업(유사 비교 등) — 줄에 넣고 끝날 때까지 기다린다"""
        job = self.submit(kind, fn, prio=0)
        if not job["_ev"].wait(timeout):
            job["cancel"] = True
            raise TimeoutError("GPU 작업이 밀려 있습니다 — 잠시 뒤 다시")
        if job["status"] != "done":
            raise RuntimeError(job["error"] or job["status"])
        return job["result"]

    def get(self, jid):
        return self.jobs.get(jid)

    def cancel(self, jid):
        j = self.jobs.get(jid)
        if j and j["status"] in ("queued", "running"):
            j["cancel"] = True
            if j["status"] == "queued":
                j["status"] = "canceled"; j["finished"] = time.time(); j["_ev"].set()
        return j

    def waiting(self, before_jid=None):
        """줄에 선 작업 수(판독 대기 안내)"""
        with self.lock:
            return sum(1 for j in self.jobs.values() if j["status"] == "queued")

    def _gc(self):
        now = time.time()
        with self.lock:
            for k in [k for k, j in self.jobs.items()
                      if j["finished"] and now - j["finished"] > self.keep]:
                self.jobs.pop(k, None)

    def _loop(self):
        while True:
            prio, _, jid, fn = self.q.get()
            job = self.jobs.get(jid)
            if not job or job["status"] != "queued":
                continue
            job["status"] = "running"; job["started"] = time.time(); self.running = jid
            try:
                job["result"] = fn(job)
                job["status"] = "canceled" if job["cancel"] else "done"
            except Canceled:
                job["status"] = "canceled"
            except Exception as e:
                traceback.print_exc()
                job["status"] = "error"; job["error"] = f"{type(e).__name__}: {e}"[:500]
            job["finished"] = time.time(); self.running = None
            job["_ev"].set()

    @staticmethod
    def public(job, with_result=True):
        d = {k: v for k, v in job.items() if not k.startswith("_") and k != "cancel"}
        if not with_result:
            d.pop("result", None)
        return d
