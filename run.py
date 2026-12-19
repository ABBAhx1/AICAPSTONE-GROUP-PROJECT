"""Run the complete local demo with Python's standard-library HTTP server.

The React/Vite UI is served from the checked-in build in frontend/dist. This
entry point does not start Node, FastAPI, or Uvicorn.
"""
import base64
import hashlib
import hmac
import json
import os
import tempfile
from email.parser import BytesParser
from email.policy import default
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from app.extraction import extract
from app.pms import PMSApi
from app.workflow import ApprovalError, Workflow

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "frontend" / "dist"
os.environ.setdefault("JWT_SECRET", "local-demo-secret-change-before-deployment")
os.environ.setdefault("PMS_DB", str(ROOT / "pms.db"))
SECRET = os.environ["JWT_SECRET"].encode()
USERS = {"patient1": "patient", "tech1": "technician", "rph1": "pharmacist", "admin1": "admin"}
pms = PMSApi(os.environ["PMS_DB"])
workflow = Workflow(pms)
MAX_UPLOAD = 10 * 1024 * 1024
DEV_ORIGINS = {"http://localhost:5173", "http://127.0.0.1:5173"}


def b64(value):
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode()


def token_for(user_id, role):
    head = b64(b'{"alg":"HS256","typ":"JWT"}')
    body = b64(json.dumps({"sub": user_id, "role": role}).encode())
    signature = b64(hmac.new(SECRET, f"{head}.{body}".encode(), hashlib.sha256).digest())
    return f"{head}.{body}.{signature}"


def decode_token(raw):
    try:
        head, body, signature = raw.split(".")
        expected = b64(hmac.new(SECRET, f"{head}.{body}".encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(signature, expected):
            return None
        return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except (ValueError, TypeError, json.JSONDecodeError):
        return None


def view(submission):
    keys = ("id", "status", "confirmed", "review", "decision", "txn_id", "error", "pms_after")
    return {**{key: submission.get(key) for key in keys}, "timeline": workflow.timeline(submission["id"])}


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(DIST), **kwargs)

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        origin = self.headers.get("Origin")
        if origin in DEV_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        super().end_headers()

    def do_OPTIONS(self):
        origin = self.headers.get("Origin")
        if origin not in DEV_ORIGINS:
            self.send_error(403, "origin not permitted")
            return
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Vary", "Origin")
        self.end_headers()

    def send_json(self, payload, status=200):
        body = json.dumps(payload, default=str).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length > MAX_UPLOAD + 1024 * 1024:
            raise ValueError("request too large")
        return json.loads(self.rfile.read(length) or b"{}")

    def require_user(self, roles):
        raw = self.headers.get("Authorization", "").removeprefix("Bearer ")
        current = decode_token(raw)
        if not current:
            self.send_json({"detail": "invalid or missing token"}, 401)
            return None
        if current.get("role") not in roles:
            self.send_json({"detail": "role not permitted"}, 403)
            return None
        return current

    def submission_for(self, sid, current):
        item = workflow.subs.get(sid)
        if not item or (current["role"] in ("patient", "technician") and item["owner"] != current["sub"]):
            self.send_json({"detail": "submission not found"}, 404)
            return None
        return item

    def do_GET(self):
        path = unquote(urlsplit(self.path).path)
        if path == "/queue":
            current = self.require_user(("pharmacist",))
            if current:
                self.send_json([view(item) for item in workflow.subs.values() if item["status"] == "queued"])
            return
        if path.startswith("/prescriptions/") and path.endswith("/timeline"):
            current = self.require_user(("patient", "technician", "pharmacist", "admin"))
            if not current:
                return
            sid = path.split("/")[2]
            item = self.submission_for(sid, current)
            if item:
                status = item["status"] if isinstance(item["status"], str) else "confirmed"
                self.send_json({"id": sid, "status": status, "timeline": workflow.timeline(sid)})
            return
        if path.startswith("/pms/dashboard/"):
            current = self.require_user(("pharmacist", "admin"))
            if not current:
                return
            sid = path.rsplit("/", 1)[-1]
            item = self.submission_for(sid, current)
            if item:
                evidence = (item.get("review") or {}).get("evidence", {})
                status = item["status"] if isinstance(item["status"], str) else "confirmed"
                self.send_json({"id": sid, "status": status, "patient": evidence.get("patient"),
                                "before": {"prescriptions": evidence.get("prescriptions", []),
                                           "dispensing_history": evidence.get("all_dispensing_history", [])},
                                "after": item.get("pms_after"), "timeline": workflow.timeline(sid)})
            return
        if path.startswith("/audit/"):
            current = self.require_user(("pharmacist", "admin"))
            if current:
                self.send_json(pms.audit_log(path.rsplit("/", 1)[-1]))
            return
        if path == "/health":
            self.send_json({"ok": True, "service": "Wellspring Pharmacy local demo"})
            return
        if not DIST.is_dir():
            self.send_error(503, "Frontend build missing. Run npm run build once, then start this server again.")
            return
        if path == "/":
            self.path = "/index.html"
        super().do_GET()

    def do_POST(self):
        path = unquote(urlsplit(self.path).path)
        try:
            if path == "/login":
                data = self.read_json()
                user_id = data.get("user_id")
                if user_id not in USERS:
                    self.send_json({"detail": "unknown test user"}, 401)
                    return
                self.send_json({"token": token_for(user_id, USERS[user_id]), "role": USERS[user_id]})
                return
            if path == "/prescriptions":
                current = self.require_user(("patient", "technician"))
                if not current:
                    return
                length = int(self.headers.get("Content-Length", "0"))
                if length > MAX_UPLOAD + 1024 * 1024:
                    self.send_json({"detail": "Image is too large. Maximum size is 10 MB."}, 413)
                    return
                raw = self.rfile.read(length)
                envelope = (f"Content-Type: {self.headers.get('Content-Type', '')}\r\n"
                            "MIME-Version: 1.0\r\n\r\n").encode() + raw
                message = BytesParser(policy=default).parsebytes(envelope)
                part = next((p for p in message.iter_parts() if p.get_param("name", header="content-disposition") == "file"), None)
                if not part:
                    self.send_json({"detail": "Please choose a prescription image."}, 400)
                    return
                filename = Path(part.get_filename() or "prescription.png").name
                suffix = Path(filename).suffix.lower()
                with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as image_file:
                    image_file.write(part.get_payload(decode=True) or b"")
                    image_path = image_file.name
                try:
                    extracted = extract(image_path)
                finally:
                    Path(image_path).unlink(missing_ok=True)
                sid = workflow.create(current["sub"], extracted)
                self.send_json({"submission_id": sid, **{key: extracted[key] for key in ("fields", "status", "sig_structured")},
                                "timeline": workflow.timeline(sid)})
                return
            if path.startswith("/prescriptions/") and path.endswith("/confirm"):
                current = self.require_user(("patient", "technician"))
                if not current:
                    return
                sid = path.split("/")[2]
                if not self.submission_for(sid, current):
                    return
                result = workflow.confirm(current["sub"], sid, self.read_json().get("corrections", {}))
                self.send_json(view(result))
                return
            if path.startswith("/prescriptions/") and path.endswith("/decision"):
                current = self.require_user(("pharmacist",))
                if not current:
                    return
                sid = path.split("/")[2]
                body = self.read_json()
                result = workflow.decide(current["sub"], current["role"], sid, body.get("choice"), body.get("note", ""))
                if body.get("choice") == "approve":
                    result = workflow.execute(sid)
                self.send_json(view(result))
                return
            self.send_json({"detail": "not found"}, 404)
        except (ApprovalError, ValueError, KeyError) as exc:
            self.send_json({"detail": str(exc)}, 409)
        except Exception as exc:
            self.send_json({"detail": str(exc)}, 500)

    def log_message(self, fmt, *args):
        print(f"[{self.log_date_time_string()}] {fmt % args}")


def main():
    if not DIST.is_dir():
        raise SystemExit("Build frontend/dist first. The bundled runner does not need Node at runtime.")
    server = ThreadingHTTPServer(("127.0.0.1", 8000), Handler)
    print("Wellspring Pharmacy is ready at http://127.0.0.1:8000")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping Wellspring Pharmacy…")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
