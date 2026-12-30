"""The queue and the worker process behind the website.

One map is worked on at a time, because memory is the scarce thing on a small server. Everyone else sees their
place in the line. The worker is a separate process with a memory cap and a time limit: when a job is too much,
that process is replaced and the site carries on.
"""
import logging
import multiprocessing as mp
import os
import sys
import threading
import time
import uuid

log = logging.getLogger("mapcomposer.web")

QUEUED, RUNNING, DONE, FAILED, REPLACED = "queued", "running", "done", "failed", "replaced"
IDLE_SECONDS = 120            # a worker with nothing to do gives its memory back after this
KEEP_ANSWERS = 600            # seconds a finished job can still be asked about


class Busy(Exception):
    """The line is full; the message says what to do."""


class Job:
    def __init__(self, sid, folder, kind, body, who):
        self.id = uuid.uuid4().hex
        self.sid, self.folder, self.kind, self.body, self.who = sid, folder, kind, body, who
        self.state, self.result, self.error = QUEUED, None, None
        self.made, self.started, self.ended = time.time(), None, None


class Engine:
    def __init__(self, job_mb=0, job_seconds=300, max_queue=12, max_per_visitor=4, max_mpx=400, max_features=300_000):
        self.limits = dict(job_mb=job_mb, max_mpx=max_mpx, max_features=max_features)
        self.job_mb, self.job_seconds = job_mb, job_seconds
        self.max_queue, self.max_per_visitor = max_queue, max_per_visitor
        self.queue, self.jobs, self.running = [], {}, None
        self.cond = threading.Condition()
        self.proc = self.conn = self.folder = None
        self.forking = sys.platform.startswith("linux")
        self.ctx = mp.get_context("forkserver" if self.forking else "spawn")
        self.thread = None

    # ---------------------------------------------------------------- called by web requests
    def start(self):
        with self.cond:
            if self.thread is None:
                self.thread = threading.Thread(target=self._loop, name="map-queue", daemon=True)
                self.thread.start()

    def submit(self, sid, folder, kind, body, who=""):
        self.start()
        with self.cond:
            self._forget_old()
            place = None
            if kind == "preview":                      # only the newest preview of a map matters; it keeps the old place
                for j in [q for q in self.queue if q.sid == sid and q.kind == "preview"]:
                    if not any(q.sid == sid for q in self.queue[self.queue.index(j) + 1:]):
                        place = self.queue.index(j)
                    self.queue.remove(j)
                    self._end(j, REPLACED)
            if kind == "check":                        # choices made while waiting join the waiting check
                j = next((q for q in self.queue if q.sid == sid and q.kind == "check"), None)
                if j:
                    j.body = dict(layers=(j.body.get("layers") or []) + (body.get("layers") or []))
                    return j
            mine = sum(1 for q in self.queue if q.who == who) + (1 if self.running and self.running.who == who else 0)
            if mine >= self.max_per_visitor:
                raise Busy(f"You already have {mine} jobs waiting. Let them finish first, then try again.")
            if len(self.queue) >= self.max_queue:
                raise Busy("Many people are making maps right now. Please try again in a minute.")
            j = Job(sid, folder, kind, body, who)
            self.queue.insert(len(self.queue) if place is None else place, j)
            self.jobs[j.id] = j
            self.cond.notify_all()
            return j

    def status(self, job_id):
        """What to tell the browser about a job, or None when it is unknown."""
        with self.cond:
            j = self.jobs.get(job_id)
            if j is None:
                return None
            out = dict(id=j.id, kind=j.kind, state=j.state)
            if j.state == QUEUED:
                out["ahead"] = self.queue.index(j) + (1 if self.running else 0)
            elif j.state == RUNNING:
                out["seconds"] = round(time.time() - j.started)
            elif j.state == DONE:
                out["result"] = j.result
            elif j.state == FAILED:
                out["error"] = j.error
            return out

    def in_use(self, sid):
        with self.cond:
            return bool(self.running and self.running.sid == sid) or any(q.sid == sid for q in self.queue)

    # ---------------------------------------------------------------- the queue
    def _end(self, j, state, result=None, error=None):
        j.state, j.result, j.error, j.ended = state, result, error, time.time()
        j.body = None

    def _forget_old(self):
        old = time.time() - KEEP_ANSWERS
        for k in [k for k, j in self.jobs.items() if j.ended and j.ended < old]:
            del self.jobs[k]

    def _loop(self):
        try:
            self._warm_up()
        except Exception:
            log.exception("warm-up")
        while True:
            with self.cond:
                if not self.queue:
                    self.cond.wait(timeout=IDLE_SECONDS if self.proc else None)
                j = self.queue.pop(0) if self.queue else None
                if j:
                    self.running = j
                    j.state, j.started = RUNNING, time.time()
            if j is None:
                self._stop_worker()                    # idle: free the memory
                continue
            try:
                state, value = self._run(j)
            except Exception:
                log.exception("job %s failed", j.kind)
                self._stop_worker()
                state, value = "broken", ""
            with self.cond:
                self.running = None
                if state == "done":
                    self._end(j, DONE, result=value)
                else:
                    self._end(j, FAILED, error=self._explain(j, state, value))

    def _explain(self, j, state, value):
        doing = "This map" if j.kind in ("preview", "export") else "This data"
        if state == "failed":
            return value
        if state == "too_big":
            return (f"{doing} needs more memory than this site has. Try A4, fewer or smaller layers, or a smaller area. "
                    "The Windows tool has no such limit.")
        if state == "too_slow":
            return (f"{doing} took longer than {self.job_seconds / 60:.0f} minutes, so it was stopped. Try a smaller area or "
                    "simpler layers, or use the Windows tool.")
        if state == "crashed":
            return (f"{doing} could not be processed: a file may be damaged, or too big for this site. Export the layers again "
                    "from QGIS, or use the Windows tool.")
        log.error("job %s %s:\n%s", j.kind, j.id, value)
        return f"Something went wrong on the server while working on this. Please try again. (Code {j.id[:8]})"

    # ---------------------------------------------------------------- the worker process
    def _warm_up(self):
        """Load the map engine once, ahead of the first visitor."""
        if not self.forking:
            return
        from multiprocessing import forkserver
        main = sys.modules.get("__main__")
        if main is not None and getattr(main, "__spec__", None) is None and hasattr(main, "__file__"):
            del main.__file__                          # else every worker would load the web server's start script again
        self.ctx.set_forkserver_preload(["webapp.jobs"])
        forkserver.ensure_running()

    def _start_worker(self):
        from .worker import run
        mine, theirs = self.ctx.Pipe()
        self.proc = self.ctx.Process(target=run, args=(theirs, self.limits), name="map-worker", daemon=True)
        self.proc.start()
        theirs.close()
        self.conn = mine

    def _stop_worker(self):
        if self.conn is not None:
            self.conn.close()
        if self.proc is not None:
            self.proc.kill()
            self.proc.join(5)
        self.proc = self.conn = self.folder = None

    def _run(self, j):
        if self.proc is not None and (not self.proc.is_alive() or (self.forking and self.folder != j.folder)):
            self._stop_worker()                        # another map: start clean, so memory never adds up
        if self.proc is None:
            self._start_worker()
        self.folder = j.folder
        try:
            self.conn.send((j.kind, j.folder, j.body))
            if not self.conn.poll(self.job_seconds):
                self._stop_worker()
                return "too_slow", None
            state, value = self.conn.recv()
        except (EOFError, OSError):                    # the process died: out of memory, or a crash in a file reader
            code = self.proc.exitcode if self.proc.join(5) is None else None
            log.warning("worker stopped during %s (exit code %s)", j.kind, code)
            self._stop_worker()
            if code in (0, 1):                         # it never got going: a fault of the site, not of the data
                return "broken", f"the worker ended with exit code {code}"
            # -9: stopped by the system for its memory; above 1: some Python builds end so when memory runs out
            return ("too_big" if code is None or code == -9 or code > 1 else "crashed"), None
        if state in ("too_big", "broken"):
            self._stop_worker()
        return state, value

    def close(self):
        self._stop_worker()


def limits_from_env(env=os.environ):
    return dict(job_mb=float(env.get("MAPCOMPOSER_JOB_MB", "0")), job_seconds=float(env.get("MAPCOMPOSER_JOB_SECONDS", "300")),
                max_queue=int(env.get("MAPCOMPOSER_MAX_QUEUE", "12")), max_per_visitor=int(env.get("MAPCOMPOSER_MAX_PER_VISITOR", "4")),
                max_mpx=float(env.get("MAPCOMPOSER_MAX_MPX", "400")), max_features=int(env.get("MAPCOMPOSER_MAX_FEATURES", "300000")))
