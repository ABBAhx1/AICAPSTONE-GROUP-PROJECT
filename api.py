"""FastAPI layer (thin). Run: uvicorn app.api:app --reload   -- NOT executed in the build sandbox (no fastapi installed)."""
import os, shutil, tempfile
import jwt
from fastapi import Depends, FastAPI, File, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from .extraction import extract
from .pms import PMSApi
from .workflow import ApprovalError, Workflow

SECRET = os.environ.get("JWT_SECRET", "dev-only-change-me")
USERS = {"patient1": "patient", "tech1": "technician", "rph1": "pharmacist", "admin1": "admin"}  # FR-01 test identifiers
pms = PMSApi(os.environ.get("PMS_DB", "pms.db"))
wf = Workflow(pms)
app = FastAPI(title="AI Pharmacy Prescription Processing Agent")
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"], allow_methods=["*"], allow_headers=["*"])


def user(authorization: str = Header(None)):
    try:
        return jwt.decode((authorization or "").removeprefix("Bearer "), SECRET, algorithms=["HS256"])
    except Exception:
        raise HTTPException(401, "invalid or missing token")


def require(*roles):
    def dep(u=Depends(user)):
        if u["role"] not in roles:
            raise HTTPException(403, "role not permitted")
        return u
    return dep


class Login(BaseModel): user_id: str
class Confirm(BaseModel): corrections: dict = {}
class Decision(BaseModel): choice: str; note: str = ""


@app.post("/login")
def login(b: Login):
    if b.user_id not in USERS:
        raise HTTPException(401, "unknown test user")
    return {"token": jwt.encode({"sub": b.user_id, "role": USERS[b.user_id]}, SECRET, algorithm="HS256"), "role": USERS[b.user_id]}


@app.post("/prescriptions")
def upload(file: UploadFile = File(...), u=Depends(require("patient", "technician"))):
    tmp = os.path.join(tempfile.mkdtemp(), os.path.basename(file.filename or "rx.png"))
    with open(tmp, "wb") as out:
        shutil.copyfileobj(file.file, out)
    try:
        ex = extract(tmp)
    except ValueError as e:
        raise HTTPException(422, str(e))
    sid = wf.create(u["sub"], ex)
    return {"submission_id": sid, **{k: ex[k] for k in ("fields", "status", "sig_structured")},
            "timeline": wf.timeline(sid)}


@app.post("/prescriptions/{sid}/confirm")
def confirm(sid: str, b: Confirm, u=Depends(require("patient", "technician"))):
    return _view(wf.confirm(u["sub"], sid, b.corrections))


@app.get("/queue")
def queue(u=Depends(require("pharmacist"))):
    return [_view(s) for s in wf.subs.values() if s["status"] == "queued"]


@app.get("/prescriptions/{sid}/timeline")
def timeline(sid: str, u=Depends(require("patient", "technician", "pharmacist", "admin"))):
    s = wf.subs.get(sid)
    if not s or (u["role"] in ("patient", "technician") and s["owner"] != u["sub"]):
        raise HTTPException(404, "submission not found")
    return {"id": sid, "status": s["status"] if isinstance(s["status"], str) else "confirmed", "timeline": wf.timeline(sid)}


@app.get("/pms/dashboard/{sid}")
def pms_dashboard(sid: str, u=Depends(require("pharmacist", "admin"))):
    s = wf.subs.get(sid)
    if not s or (u["role"] in ("patient", "technician") and s["owner"] != u["sub"]):
        raise HTTPException(404, "submission not found")
    evidence = (s.get("review") or {}).get("evidence", {})
    return {"id": sid, "status": s["status"] if isinstance(s["status"], str) else "confirmed",
            "patient": evidence.get("patient"),
            "before": {"prescriptions": evidence.get("prescriptions", []),
                       "dispensing_history": evidence.get("all_dispensing_history", [])},
            "after": s.get("pms_after"), "timeline": wf.timeline(sid)}


@app.post("/prescriptions/{sid}/decision")
def decide(sid: str, b: Decision, u=Depends(require("pharmacist"))):
    try:
        s = wf.decide(u["sub"], u["role"], sid, b.choice, b.note)
        return _view(wf.execute(sid) if b.choice == "approve" else s)
    except (ApprovalError, ValueError) as e:
        raise HTTPException(409, str(e))


@app.get("/audit/{sid}")
def audit(sid: str, u=Depends(require("pharmacist", "admin"))):
    return pms.audit_log(sid)


def _view(s):
    return {k: s.get(k) for k in ("id", "status", "confirmed", "review", "decision", "txn_id", "error", "pms_after")} | {"timeline": wf.timeline(s["id"])}
