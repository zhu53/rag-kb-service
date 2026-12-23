"""W11-D1 最小可跑：Celery + Redis 的一条任务，从入队到出结果。

跑法（仓库根目录 python-backend-roadmap）：
    & .\kb-service\.venv\Scripts\python.exe -u .\progress\week11\probes\w11_demo.py

它自己起一个 fakeredis 的真 TCP 端口 6399 当 broker（本机没有 redis-server），
再起一个真 celery worker 子进程去消费——你看到的每一行都是实际的运行读数。

分三段：
    A. 没有 worker 时投递一条任务：消息在 Redis 里长什么样、投递有多快
    B. 真 worker 消费：队列清空、结果写进 celery-task-meta-<id>
    C. 测试用的 eager 模式：不连 broker，delay 直接同步执行
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from celery import Celery
from fakeredis import TcpFakeServer

PORT = 6399
BROKER = f"redis://127.0.0.1:{PORT}/0"
THIS = Path(__file__).resolve().name  # w11_demo.py —— worker 子进程用 -A w11_demo 找到这个模块

app = Celery("w11demo", broker=BROKER, backend=BROKER)
app.conf.task_default_queue = "demo_q"
app.conf.broker_connection_retry_on_startup = False
app.conf.task_publish_retry = False
app.conf.worker_prefetch_multiplier = 1


@app.task(name="w11demo.add")
def add(x: int, y: int) -> int:
    """最小任务：两个数相加。真实项目里换成 run_index(doc_id, content)。"""
    return x + y


def _start_broker() -> TcpFakeServer:
    server = TcpFakeServer(("127.0.0.1", PORT), server_type="redis")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _start_worker() -> subprocess.Popen[str]:
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    return subprocess.Popen(
        [
            sys.executable,
            "-m",
            "celery",
            "-A",
            THIS.removesuffix(".py"),
            "worker",
            "--pool=solo",
            "-l",
            "INFO",
        ],
        cwd=str(Path(__file__).resolve().parent),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )


def main() -> None:
    server = _start_broker()
    import redis

    r = redis.Redis(host="127.0.0.1", port=PORT, decode_responses=True)
    r.flushdb()

    # ---------------- A. 只有生产者：消息在队列里 ----------------
    t0 = time.perf_counter()
    res = add.delay(20, 22)
    first_ms = (time.perf_counter() - t0) * 1000
    print(f"A. task id = {res.id}")
    raw = r.lindex("demo_q", 0)  # 队列里目前只有这一条
    msg = json.loads(raw) if raw else {}
    print(f"   消息 5 个键：{sorted(msg.keys())}")
    print(f"   headers 里的关键字段：task={msg['headers']['task']} id={msg['headers']['id']}")
    body = json.loads(base64.b64decode(msg["body"]).decode())
    print(f"   body 解码 = {body[:2]}  （args、kwargs；base64 是因为消息体可以是二进制）")
    t0 = time.perf_counter()
    add.delay(1, 1)
    second_ms = (time.perf_counter() - t0) * 1000
    print(f"   投递耗时：第一条 {first_ms:.1f} ms（含建连），第二条 {second_ms:.1f} ms（复用连接）")
    print(f"   LLEN demo_q = {r.llen('demo_q')}（worker 还没起，消息就在这个 list 里等）")

    # ---------------- B. 真 worker 消费 ----------------
    proc = _start_worker()
    lines: list[str] = []

    def pump() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            lines.append(line.rstrip())

    threading.Thread(target=pump, daemon=True).start()

    meta_key = f"celery-task-meta-{res.id}"
    meta = None
    for _ in range(300):  # 最多等 30s（实测冷启动约 3s）
        meta = r.get(meta_key)
        if meta is not None:
            break
        if proc.poll() is not None:
            break
        time.sleep(0.1)

    print("\nB. worker 消费后：")
    if meta is None:
        print("   !! 没等到 meta，worker 日志最后几行：")
        for ln in lines[-10:]:
            print("     ", ln)
    else:
        print(f"   {meta_key} = {meta}")
        print(f"   它的 TTL = {r.ttl(meta_key)} 秒（result backend 默认保留 24h）")
        print(f"   LLEN demo_q = {r.llen('demo_q')}（队列被清空 = 消费了）")
        for ln in lines:
            if "received" in ln or "succeeded" in ln:
                print("   worker 日志:", ln.split("] ")[-1])

    # ---------------- C. eager 模式：测试里不连 broker ----------------
    eager = Celery("eager")
    eager.conf.task_always_eager = True
    eager.conf.task_eager_propagates = True

    @eager.task(name="eager.add")
    def eager_add(x: int, y: int) -> int:
        return x + y

    out = eager_add.delay(1, 2)
    print(f"\nC. eager 模式 delay 直接同步执行 -> result={out.result} state={out.state}")

    proc.terminate()
    try:
        proc.wait(timeout=5)
    except Exception:  # noqa: BLE001
        proc.kill()
    r.close()
    server.shutdown()
    os._exit(0)


if __name__ == "__main__":
    main()
