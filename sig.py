"""SIG handling: the original text is always preserved; interpretation is separate.
Unknown/ambiguous abbreviations are flagged for review, never guessed (Attachment G)."""
import re

ROUTES = {"po": "oral", "sl": "sublingual", "top": "topical", "inh": "inhalation"}
FREQ = {"qd": "once daily", "daily": "once daily", "bid": "twice daily", "tid": "three times daily",
        "qid": "four times daily", "qhs": "at bedtime", "q4h": "every 4 hours", "q6h": "every 6 hours",
        "q8h": "every 8 hours", "q12h": "every 12 hours"}
FORMS = {"tab": "tablet", "tabs": "tablet", "cap": "capsule", "caps": "capsule", "puff": "puff", "puffs": "puff"}
AMBIGUOUS = {"u", "hs", "qod"}


def parse_sig(original: str) -> dict:
    tokens = re.findall(r"[A-Za-z0-9./]+", original.lower())
    out = {"original": original, "dose": None, "form": None, "route": None,
           "frequency": None, "prn": False, "needs_review": False, "unrecognized": []}
    for i, t in enumerate(tokens):
        if t == "prn":
            out["prn"] = True
        elif re.fullmatch(r"\d+(\.\d+)?", t) and out["dose"] is None and i == 0:
            out["dose"] = float(t)
        elif t in FORMS:
            out["form"] = FORMS[t]
        elif t in ROUTES:
            out["route"] = ROUTES[t]
        elif t in FREQ:
            out["frequency"] = FREQ[t]
        elif t in AMBIGUOUS:
            out["needs_review"] = True
            out["unrecognized"].append(t)
        elif t in {"x", "for", "days", "with", "food", "pain", "as", "needed", "at", "night"}:
            continue
        elif not re.fullmatch(r"\d+", t):
            out["unrecognized"].append(t)
    if out["dose"] is None or out["frequency"] is None or out["unrecognized"]:
        out["needs_review"] = True
    return out
