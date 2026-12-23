"""W11 本地开发脚手架：用 fakeredis 起一个真 TCP 端口的 Redis 兼容 broker。

为什么需要它：本机没有 Docker / redis-server。W10 起项目就用 fakeredis 起**真 TCP 端口**
走标准 redis 协议（`tests/test_cache.py` 的 6392）；W11 的 Celery worker 也是另一个进程，
必须连一个真实端口——本脚本就是那个"本地 Redis"。

生产环境不跑它：把 broker URL 指向真 Redis（`redis://host:6379/0`）即可，代码一行不改。

跑法（kb-service 目录，PowerShell）：
    & .\.venv\Scripts\python.exe scripts\dev_broker.py
看到 `fake redis broker listening on 127.0.0.1:6399` 就保持这个终端别关；Ctrl+C 退出。
"""

from __future__ import annotations

import argparse
import os

from fakeredis import TcpFakeServer

DEFAULT_PORT = 6399


def main() -> None:
    parser = argparse.ArgumentParser(description="本地 fakeredis TCP broker（W11 教学脚手架）")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args()
    port: int = args.port

    server = TcpFakeServer(("127.0.0.1", port), server_type="redis")
    print(f"fake redis broker listening on 127.0.0.1:{port} (Ctrl+C 退出)", flush=True)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        # socket 服务器的连接处理线程可能在阻塞读；直接退出进程避免卡在 join。
        os._exit(0)


if __name__ == "__main__":
    main()
