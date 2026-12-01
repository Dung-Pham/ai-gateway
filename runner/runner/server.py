import hmac
import json
import os
import re
import shutil
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import __version__
from .adapters import make_adapter
from .config import sha256_file
from .context import Ctx
from .errors import RunnerError
from .proc import build_env, run_cli


class RunnerService:
    """Trạng thái dùng chung: giới hạn song song và NGẮT MẠCH khi CLI vi phạm chính sách."""

    def __init__(self, cfg, adapter=None):
        self.cfg = cfg
        self.adapter = adapter or make_adapter(cfg)
        self.sem = threading.BoundedSemaphore(cfg.max_concurrency)
        self.tripped = False
        self.inflight = 0
        self.lock = threading.Lock()
        from .login import LoginManager
        self.login = LoginManager(cfg, self.adapter)
        self._sess_locks = {}
        self._sess_guard = threading.Lock()

    # -- phiên kéo dài (claude --resume) ------------------------------------
    @staticmethod
    def _session_of(req):
        s = req.get("session")
        if s is None:
            return None
        ok = isinstance(s, dict) and re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", str(s.get("id", ""))) and s.get("action") in ("new", "resume", "close")
        if not ok:
            raise RunnerError("bad_request", "Phiên không hợp lệ.")
        return {"id": str(s["id"]), "action": s["action"]}

    def _session_lock(self, sid):
        with self._sess_guard:
            return self._sess_locks.setdefault(sid, threading.Lock())

    def _session_count(self):
        root = os.path.join(self.cfg.work_root, "sessions")
        return len(os.listdir(root)) if os.path.isdir(root) else 0

    def close_session(self, sid):
        shutil.rmtree(Ctx.session_dir(self.cfg, sid), ignore_errors=True)
        with self._sess_guard:
            self._sess_locks.pop(sid, None)

    def reap_sessions(self, now=None):
        """Xóa phiên không dùng quá session_ttl_s. Trả số phiên đã xóa."""
        root, n, now = os.path.join(self.cfg.work_root, "sessions"), 0, now or time.time()
        if not os.path.isdir(root):
            return 0
        for name in os.listdir(root):
            d = os.path.join(root, name)
            try:
                if now - os.stat(d).st_mtime > self.cfg.session_ttl_s and self._session_lock(name).acquire(blocking=False):
                    self.close_session(name)
                    n += 1
            except OSError:
                pass
        return n

    def execute(self, req: dict):
        """Trả (http_status, body). CLI lỗi vẫn là HTTP 200 với ok=false; chỉ lỗi truyền tải mới dùng mã khác."""
        if self.tripped:
            return 503, {"ok": False, "error_class": "tripped", "message": "Runner đã ngắt mạch vì vi phạm chính sách."}
        try:
            sess = self._session_of(req)
            if sess is not None and sess["action"] == "close":
                self.close_session(sess["id"])
                return 200, {"ok": True, "closed": True}
            self.adapter.validate(req)
            if sess is not None and not getattr(self.adapter, "supports_sessions", False):
                raise RunnerError("unsupported", "Runner này chưa hỗ trợ phiên kéo dài.")
        except RunnerError as e:
            return 400, {"ok": False, "error_class": e.error_class, "message": e.message}
        if sess is not None:
            if sess["action"] == "resume" and not os.path.isdir(Ctx.session_dir(self.cfg, sess["id"])):
                return 200, {"ok": False, "error_class": "session_not_found", "message": "Phiên không còn (hết hạn hoặc runner đã khởi động lại)."}
            if sess["action"] == "new" and self._session_count() >= self.cfg.session_max:
                return 503, {"ok": False, "error_class": "busy", "message": "Hết chỗ giữ phiên."}
            slock = self._session_lock(sess["id"])
            if not slock.acquire(blocking=False):
                return 503, {"ok": False, "error_class": "busy", "message": "Phiên đang được dùng bởi một yêu cầu khác."}
        if not self.sem.acquire(blocking=False):
            if sess is not None:
                slock.release()
            return 503, {"ok": False, "error_class": "busy", "message": "Hết chỗ chạy song song."}
        with self.lock:
            self.inflight += 1
        ctx = None
        t0 = time.monotonic()
        try:
            rid = str(req.get("request_id", ""))[:40]
            ctx = Ctx.open_session(self.cfg, sess["id"], rid, create=sess["action"] == "new") if sess is not None else Ctx.create(self.cfg, rid)
            if ctx is None:
                raise RunnerError("session_not_found", "Phiên không còn.")
            ctx.session = sess
            ctx.model = req["model"]
            ctx.capability = req.get("capability", "text")
            ctx.search = req.get("_search")
            self.adapter.prepare(ctx)
            args, stdin, extra = self.adapter.command(ctx, req)
            env = build_env(self.cfg, ctx.home, ctx.tmp, extra)
            rc, out, err = run_cli(args, stdin_bytes=stdin, env=env, cwd=ctx.work, timeout=self.cfg.timeout_s, max_out=self.cfg.max_output_bytes)
            result = self.adapter.parse(ctx, rc, out, err)
            self.adapter.post_check(ctx)
            result["duration_ms"] = int((time.monotonic() - t0) * 1000)
            if sess is not None:
                result["session"] = {"id": sess["id"]}
            return 200, {"ok": True, **result}
        except RunnerError as e:
            if sess is not None and sess["action"] == "new" and ctx is not None:
                ctx.keep = False                  # phiên mới chưa có lượt nào thành công thì không giữ lại (xóa sau khi ghi ngược token)
            if e.error_class == "policy_violation":
                self.tripped = True
                print(f"[runner] NGẮT MẠCH: {e.message}", file=sys.stderr, flush=True)
            return 200, {"ok": False, "error_class": e.error_class, "message": e.message,
                         "duration_ms": int((time.monotonic() - t0) * 1000)}
        except Exception as e:  # không để lộ chi tiết nội bộ hay nội dung
            print(f"[runner] lỗi không lường trước: {type(e).__name__}", file=sys.stderr, flush=True)
            return 200, {"ok": False, "error_class": "upstream_error", "message": "Lỗi nội bộ runner."}
        finally:
            if ctx is not None:
                try:
                    self.adapter.finish(ctx)
                except Exception as e:
                    print(f"[runner] không ghi ngược token: {type(e).__name__}", file=sys.stderr, flush=True)
                ctx.destroy()
            with self.lock:
                self.inflight -= 1
            self.sem.release()
            if sess is not None:
                slock.release()


def make_handler(service: RunnerService):
    cfg = service.cfg

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "runner"
        sys_version = ""

        def setup(self):
            super().setup()
            self.connection.settimeout(30)

        # Không bao giờ ghi nội dung; chỉ dòng yêu cầu ngắn (không có thân).
        def log_message(self, fmt, *args):
            print("[runner] " + (fmt % args), file=sys.stderr, flush=True)

        def _send(self, code, obj, extra=None):
            body = json.dumps(obj, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _authed(self):
            got = self.headers.get("Authorization", "")
            return got.startswith("Bearer ") and hmac.compare_digest(got[7:].encode(), cfg.secret.encode())

        def do_GET(self):
            if self.path == "/healthz":
                return self._send(200, {"ok": True, "provider": cfg.provider, "tripped": service.tripped, "inflight": service.inflight})
            if not self._authed():
                return self._send(401, {"ok": False, "error_class": "bad_request", "message": "Không có quyền."})
            if self.path.startswith("/v1/login/status"):
                from urllib.parse import parse_qs, urlparse
                sid = (parse_qs(urlparse(self.path).query).get("session_id") or [""])[0]
                try:
                    return self._send(200, service.login.status(sid))
                except RunnerError as e:
                    return self._send(200, {"ok": False, "error_class": e.error_class, "message": e.message})
            if self.path == "/v1/info":
                info = service.adapter.info()
                info["auth"] = service.adapter.auth_info()
                info.update({"version": __version__, "cli_sha256": (sha256_file(cfg.cli_bin)[:16] if cfg.cli_sha256 else None),
                             "max_concurrency": cfg.max_concurrency, "tripped": service.tripped})
                return self._send(200, info)
            self._send(404, {"ok": False, "message": "Không có đường dẫn này."})

        def do_POST(self):
            if not self._authed():
                return self._send(401, {"ok": False, "error_class": "bad_request", "message": "Không có quyền."})
            if self.path.startswith("/v1/login/"):
                return self._login_post()
            if self.path != "/v1/run":
                return self._send(404, {"ok": False, "message": "Không có đường dẫn này."})
            try:
                n = int(self.headers.get("Content-Length", "-1"))
            except ValueError:
                n = -1
            if n < 0:
                return self._send(411, {"ok": False, "error_class": "bad_request", "message": "Thiếu Content-Length."})
            if n > cfg.max_body:
                self.close_connection = True
                return self._send(413, {"ok": False, "error_class": "bad_request", "message": "Thân yêu cầu quá lớn."}, {"Connection": "close"})
            try:
                req = json.loads(self.rfile.read(n))
                if not isinstance(req, dict):
                    raise ValueError
            except ValueError:
                return self._send(400, {"ok": False, "error_class": "bad_request", "message": "JSON không hợp lệ."})
            code, body = service.execute(req)
            self._send(code, body, {"Retry-After": "1"} if code == 503 else None)

        def _login_post(self):
            """Đăng nhập từ giao diện. Thân yêu cầu nhỏ; mã người dùng KHÔNG bao giờ được ghi log hay trả lại."""
            try:
                n = int(self.headers.get("Content-Length", "0"))
                req = json.loads(self.rfile.read(n)) if 0 < n <= 4096 else {}
                if not isinstance(req, dict):
                    raise ValueError
            except ValueError:
                return self._send(400, {"ok": False, "error_class": "bad_request", "message": "JSON không hợp lệ."})
            try:
                if self.path == "/v1/login/start":
                    return self._send(200, service.login.start())
                if self.path == "/v1/login/code":
                    return self._send(200, service.login.submit(str(req.get("session_id", "")), str(req.get("code", ""))))
                if self.path == "/v1/login/cancel":
                    return self._send(200, service.login.cancel(str(req.get("session_id", ""))))
            except RunnerError as e:
                return self._send(200, {"ok": False, "error_class": e.error_class, "message": e.message})
            self._send(404, {"ok": False, "message": "Không có đường dẫn này."})

    return Handler


def serve(service: RunnerService):
    srv = ThreadingHTTPServer((service.cfg.host, service.cfg.port), make_handler(service))
    srv.daemon_threads = True
    return srv
