"""Mock Pharmacy Management System. SQLite by default; set PMS_DB to a path (Postgres adapter: see README).
The agent only ever talks to `PMSApi`, never to the database directly (Attachment H)."""
import json, sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS patients(patient_id TEXT PRIMARY KEY, name TEXT, dob TEXT, allergies TEXT);
CREATE TABLE IF NOT EXISTS prescriptions(rx_id TEXT PRIMARY KEY, patient_id TEXT, medication TEXT, strength TEXT,
  sig TEXT, quantity INTEGER, refills INTEGER, prescriber TEXT, rx_date TEXT, status TEXT, days_supply INTEGER DEFAULT 30);
CREATE TABLE IF NOT EXISTS dispensing(id INTEGER PRIMARY KEY AUTOINCREMENT, rx_id TEXT, dispense_date TEXT, quantity INTEGER, status TEXT);
CREATE TABLE IF NOT EXISTS transactions(txn_id INTEGER PRIMARY KEY AUTOINCREMENT, submission_id TEXT, payload TEXT, status TEXT, created TEXT);
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, actor TEXT, action TEXT, ref TEXT, detail TEXT);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit BEGIN SELECT RAISE(ABORT,'audit is immutable'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit BEGIN SELECT RAISE(ABORT,'audit is immutable'); END;
"""

SEED_PATIENTS = [
    ("P001", "Jane Test", "1980-04-12", ["none"]),
    ("P002", "Omar Sample", "1975-09-30", ["penicillin"]),
    ("P003", "Lin Demo", "1991-01-22", ["none"]),
]
# (rx_id, patient, med, strength, sig, qty, refills, prescriber, date, status, days_supply)
SEED_RX = [
    ("RX1", "P001", "Metformin", "500 mg", "1 tab PO BID", 60, 2, "Dr. Sample", "2026-08-01", "active", 30),
    ("RX2", "P001", "Lisinopril", "10 mg", "1 tab PO daily", 30, 0, "Dr. Sample", "2026-06-01", "active", 30),
    ("RX3", "P001", "Amoxicillin", "500 mg", "1 cap PO TID", 21, 0, "Dr. Demo", "2026-03-01", "completed", 7),
    ("RX4", "P002", "Atorvastatin", "20 mg", "1 tab PO qhs", 30, 3, "Dr. Demo", "2026-09-01", "active", 30),
    ("RX5", "P003", "Sertraline", "50 mg", "1 tab PO daily", 30, 5, "Dr. Sample", "2026-10-01", "active", 30),
]
SEED_DISP = [("RX1", "2026-10-25", 60, "dispensed"), ("RX2", "2026-07-01", 30, "dispensed"),
             ("RX4", "2026-09-01", 30, "dispensed"), ("RX5", "2026-10-01", 30, "dispensed")]


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class PMSApi:
    def __init__(self, path=":memory:", seed=True):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.fail_next = False  # test hook for failure handling (FR-16)
        if seed and not self.db.execute("SELECT 1 FROM patients").fetchone():
            self.db.executemany("INSERT INTO patients VALUES(?,?,?,?)",
                                [(a, b, c, json.dumps(d)) for a, b, c, d in SEED_PATIENTS])
            self.db.executemany("INSERT INTO prescriptions VALUES(?,?,?,?,?,?,?,?,?,?,?)", SEED_RX)
            self.db.executemany("INSERT INTO dispensing(rx_id,dispense_date,quantity,status) VALUES(?,?,?,?)", SEED_DISP)
            self.db.commit()
        if seed and path != ":memory:":
            self._seed_image_records()

    def _seed_image_records(self):
        """Load the ground-truth prescriptions represented by the bundled sample images."""
        manifest = Path(__file__).resolve().parent.parent / "data" / "pms_image_seed.json"
        if not manifest.exists():
            return
        records = json.loads(manifest.read_text(encoding="utf-8"))
        for item in records:
            self.db.execute("INSERT OR IGNORE INTO patients VALUES(?,?,?,?)",
                            (item["patient_id"], item["patient_name"], item.get("patient_dob"), "[]"))
            self.db.execute("""INSERT OR IGNORE INTO prescriptions
                (rx_id,patient_id,medication,strength,sig,quantity,refills,prescriber,rx_date,status,days_supply)
                VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (f"IMG-{item['source_id']}", item["patient_id"], item["medication"], item["strength"],
                 item["sig"], item["quantity"], item["refills"], item["prescriber"], item["date"], "active", 30))
        self.db.commit()

    def _check(self):
        if self.fail_next:
            self.fail_next = False
            raise ConnectionError("PMS unavailable")

    # ---- controlled read functions ----
    def find_patient(self, name, dob=None):
        self._check()
        if not name:
            return None
        rows = self.db.execute("SELECT * FROM patients WHERE lower(name)=lower(?)", (name.strip(),)).fetchall()
        if dob:
            rows = [r for r in rows if r["dob"] == dob.strip()]
        # A name shared by multiple fictional patients is not enough to identify a record.
        if len(rows) != 1:
            return None
        r = rows[0]
        return {**dict(r), "allergies": json.loads(r["allergies"])}

    def active_prescriptions(self, patient_id):
        self._check()
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM prescriptions WHERE patient_id=? AND status='active' ORDER BY rx_id", (patient_id,))]

    def patient_prescriptions(self, patient_id):
        self._check()
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM prescriptions WHERE patient_id=? ORDER BY rx_date DESC, rx_id", (patient_id,))]

    def patient_dispensing_history(self, patient_id):
        self._check()
        return [dict(r) for r in self.db.execute(
            """SELECT d.*, p.medication, p.strength FROM dispensing d JOIN prescriptions p ON p.rx_id=d.rx_id
               WHERE p.patient_id=? ORDER BY d.dispense_date DESC, d.id DESC""", (patient_id,))]

    def dispensing_history(self, patient_id, medication):
        self._check()
        return [dict(r) for r in self.db.execute(
            """SELECT d.*, p.medication, p.days_supply FROM dispensing d JOIN prescriptions p ON p.rx_id=d.rx_id
               WHERE p.patient_id=? AND lower(p.medication)=lower(?) ORDER BY d.dispense_date""", (patient_id, medication))]

    # ---- controlled write functions ----
    def submit_transaction(self, submission_id, payload):
        self._check()
        try:
            cur = self.db.execute("INSERT INTO transactions(submission_id,payload,status,created) VALUES(?,?,?,?)",
                                  (submission_id, json.dumps(payload, sort_keys=True), "created", now()))
            txn_id = cur.lastrowid
            # An approved transaction creates an active prescription record. Dispensing is
            # a separate event and therefore does not add a history row here.
            self.db.execute(
                "INSERT INTO prescriptions VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (f"TXN{txn_id}", payload["patient_id"], payload["medication"], payload.get("strength") or "",
                 payload.get("sig") or "", int(payload.get("quantity") or 0), int(payload.get("refills") or 0),
                 payload.get("prescriber") or "", payload.get("date") or now()[:10], "active", 30))
            self.db.commit()
            return txn_id
        except Exception:
            self.db.rollback()
            raise

    def get_transaction(self, txn_id):
        r = self.db.execute("SELECT * FROM transactions WHERE txn_id=?", (txn_id,)).fetchone()
        return None if r is None else {**dict(r), "payload": json.loads(r["payload"])}

    def audit(self, actor, action, ref="", detail=None):
        self.db.execute("INSERT INTO audit(ts,actor,action,ref,detail) VALUES(?,?,?,?,?)",
                        (now(), actor, action, ref, json.dumps(detail or {}, default=str)))
        self.db.commit()

    def audit_log(self, ref=None):
        q, a = ("SELECT * FROM audit WHERE ref=? ORDER BY id", (ref,)) if ref else ("SELECT * FROM audit ORDER BY id", ())
        return [dict(r) for r in self.db.execute(q, a)]
