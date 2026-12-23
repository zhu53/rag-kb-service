"""W11 补课 · 裸机版消息队列（不用 Celery，就一个 Redis list + 一个 while 循环）。

跑法（仓库根目录 python-backend-roadmap）：
    & .\kb-service\.venv\Scripts\python.exe -u .\progress\week11\probes\mq_bare.py

它用 fakeredis 起一个真 TCP 端口 6398，分三段让你亲眼看到：
    A. 队列 = Redis 里一个 list，你自己就能 lpush / lpop
    B. 起一个 worker 子进程，while True: brpop -> 干活；你投 3 条，它一条条吃掉
    C. 干到一半把 worker 杀掉：任务还在 processing 里，重启后同一条任务会被干第二遍
       —— 这就是"至少一次"，也就是为什么任务必须幂等
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from fakeredis import TcpFakeServer

PORT = 6398
Q = "mq:jobs"
PROC = "mq:processing"
HERE = Path(__file__).resolve()


def child(mode: str) -> None:
    """worker 子进程：整个"消费者"就是下面这个 while 循环。"""
    import redis

    r = redis.Redis(host="127.0.0.1", port=PORT, decode_responses=True)
    if mode == "manual":
        # 手动确认模式的"重启恢复"：上次没干完的任务还在 processing 里，搬回队列重做
        while (job := r.lmove(PROC, Q, "RIGHT", "LEFT")) is not None:
            print(f"[worker] 恢复：{job} 从 processing 搬回队列", flush=True)

    while True:
        if mode == "auto":
            # 取走就没了（默认自动确认）：brpop 把元素从 list 移除
            got = r.brpop(Q, timeout=1)
            if got is None:
                continue
            job = got[1]
        else:
            # 先搬进 processing，干完才 LREM —— 相当于"干完再 ACK"
            job = r.brpoplpush(Q, PROC, timeout=1)
            if job is None:
                continue

        attempt = r.incr(f"runs:{job}")
        print(f"[worker] 开始 {job}（第 {attempt} 次执行）", flush=True)
        time.sleep(3.0 if job == "job-K" else 1.2)
        if mode == "manual":
            r.lrem(PROC, 1, job)
        print(f"[worker] 完成 {job}", flush=True)


def pump(proc: subprocess.Popen[str], lines: list[str]) -> None:
    def _run() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.rstrip()
            lines.append(line)
            print("   " + line, flush=True)

    threading.Thread(target=_run, daemon=True).start()


def main() -> None:
    server = TcpFakeServer(("127.0.0.1", PORT), server_type="redis")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    import redis

    r = redis.Redis(host="127.0.0.1", port=PORT, decode_responses=True)
    r.flushdb()

    def start_worker(mode: str) -> tuple[subprocess.Popen[str], list[str]]:
        proc = subprocess.Popen(
            [sys.executable, "-u", str(HERE), "worker", mode],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=dict(os.environ, PYTHONIOENCODING="utf-8"),
        )
        lines: list[str] = []
        pump(proc, lines)
        return proc, lines

    def wait_for(lines: list[str], needle: str, timeout: float) -> bool:
        end = time.time() + timeout
        while time.time() < end:
            if any(needle in ln for ln in lines):
                return True
            time.sleep(0.05)
        return False

    print("=" * 60)
    print("A. 队列长什么样：Redis 里一个 list，没有魔法")
    print("=" * 60)
    r.lpush(Q, "job-1")
    print(f"   LPUSH {Q} job-1")
    print(f"   LRANGE {Q} 0 -1  -> {r.lrange(Q, 0, -1)}")
    print(f"   LLEN {Q}         -> {r.llen(Q)}")
    popped = r.lpop(Q)
    print(f"   我自己 LPOP 取走  -> {popped!r}，取完 LLEN = {r.llen(Q)}")
    print("   刚才取走它的人就是我——消费者没有魔法，就是『从 list 里拿一条，干活』")

    print()
    print("=" * 60)
    print("B. 起一个 worker：while True: brpop -> 干活（自动确认）")
    print("=" * 60)
    w, lines = start_worker("auto")
    time.sleep(1.5)
    for job in ("job-A", "job-B", "job-C"):
        r.lpush(Q, job)
    print(f"   一次投了 3 条，LLEN {Q} = {r.llen(Q)}")
    t0 = time.time()
    while time.time() - t0 < 15:
        if sum("完成" in ln for ln in lines) >= 3:
            break
        time.sleep(0.1)
    time.sleep(0.3)
    print(f"   3 条处理完：LLEN {Q} = {r.llen(Q)}，用时 {time.time() - t0:.1f}s")
    w.terminate()
    w.wait(timeout=5)

    print()
    print("=" * 60)
    print("C. 干到一半杀 worker：任务不会丢，但会重做 -> 至少一次")
    print("=" * 60)
    r.flushdb()
    w, lines = start_worker("manual")
    time.sleep(1.5)
    r.lpush(Q, "job-K")
    wait_for(lines, "开始 job-K", 10)
    time.sleep(0.5)
    w.kill()  # 模拟 worker 进程崩了/机器断电
    w.wait(timeout=5)
    print("   >>> 已 kill worker（干到一半）")
    time.sleep(0.3)
    print(f"   队列     LRANGE {Q}     -> {r.lrange(Q, 0, -1)}")
    print(f"   处理中   LRANGE {PROC} -> {r.lrange(PROC, 0, -1)}   <- 没确认的还留着")
    print(f"   job-K 执行次数 runs:job-K = {r.get('runs:job-K')}")

    w, lines2 = start_worker("manual")
    wait_for(lines2, "完成 job-K", 15)
    time.sleep(0.3)
    print(f"   重启后 runs:job-K = {r.get('runs:job-K')}（同一条任务干了 {r.get('runs:job-K')} 遍）")
    print(f"   processing 清空 -> {r.lrange(PROC, 0, -1)}")
    w.terminate()
    w.wait(timeout=5)
    os._exit(0)


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "worker":
        child(sys.argv[2])
    else:
        main()
