import sys
import threading
import time

from .config import Config, verify_pin
from .server import RunnerService, serve


def main():
    cfg = Config.from_env()
    verify_pin(cfg)
    service = RunnerService(cfg)
    srv = serve(service)

    def reaper():
        while True:
            time.sleep(60)
            try:
                service.reap_sessions()
            except Exception as e:    # không bao giờ để luồng dọn dẹp chết âm thầm làm đầy tmpfs
                print(f"[runner] dọn phiên lỗi: {type(e).__name__}", file=sys.stderr, flush=True)
    threading.Thread(target=reaper, daemon=True).start()
    print(f"[runner] {cfg.provider} nghe tại {cfg.host}:{cfg.port} (song song tối đa {cfg.max_concurrency})", file=sys.stderr, flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
