"""tvd command line. `init` writes tv.json; `run` starts the supervisor and the API."""
from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
from typing import Callable, List, Optional

from tvd import config
from tvd.api import make_server
from tvd.daemon import Daemon
from tvd.glasshome import GlassHomeClient
from tvd.tvclient import SamsungTV
from tvd.usage import UsageLedger


def run_service(port: int, stop: threading.Event,
                on_ready: Optional[Callable] = None) -> None:
    """Run daemon loop + API until `stop` is set. Blocks."""
    policy, tv_cfg = config.load_policy(), config.load_tv()
    tv = SamsungTV(tv_cfg.ip, tv_cfg.token, tv_cfg.client_name)
    glasshome = GlassHomeClient(tv_cfg.ip, tv_cfg.glass_home_port, config.glasshome_secret())
    daemon = Daemon(tv, policy, UsageLedger(config.home() / "tv-usage.jsonl"), glasshome=glasshome)
    server = make_server(daemon, config.secret(), port=port)
    loop = threading.Thread(target=daemon.run, args=(stop,), daemon=True)
    api = threading.Thread(target=server.serve_forever, daemon=True)
    loop.start()
    api.start()
    logging.getLogger("tvd").info("listening on 127.0.0.1:%d", server.server_address[1])
    if on_ready:
        on_ready(server)
    try:
        stop.wait()
    finally:
        server.shutdown()
        server.server_close()
        loop.join(timeout=5)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="tvd")
    sub = ap.add_subparsers(dest="cmd", required=True)
    init = sub.add_parser("init", help="write tv.json from a token file")
    init.add_argument("--ip", required=True)
    init.add_argument("--mac", required=True)
    init.add_argument("--token-file", required=True)
    run = sub.add_parser("run", help="start the supervisor daemon and its API")
    run.add_argument("--port", type=int, default=8050)
    args = ap.parse_args(argv)
    if args.cmd == "init":
        try:
            config.init_tv(args.ip, args.mac, args.token_file)
        except (FileExistsError, ValueError, OSError) as e:
            print("init failed: %s" % e.__class__.__name__, file=sys.stderr)
            return 1
        print("tv.json written")
    elif args.cmd == "run":
        logging.basicConfig(stream=sys.stderr, level=logging.INFO,
                            format="%(asctime)s %(levelname)s %(message)s")
        stop = threading.Event()
        old = {sig: signal.signal(sig, lambda *_: stop.set())
               for sig in (signal.SIGTERM, signal.SIGINT)}
        try:
            run_service(args.port, stop)
        except (OSError, ValueError, KeyError) as e:
            # config.py ValueErrors start with "children.json" and name the key only: safe to print
            msg = str(e) if isinstance(e, ValueError) and str(e).startswith("children.json") else ""
            print("run failed: %s%s" % (e.__class__.__name__, ": " + msg if msg else ""), file=sys.stderr)
            return 1
        finally:
            for sig, handler in old.items():
                signal.signal(sig, handler)
    return 0


if __name__ == "__main__":
    sys.exit(main())
