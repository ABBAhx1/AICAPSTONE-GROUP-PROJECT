"""Prescription image -> structured fields.
OCR backend: Python `textract` (Tesseract) if installed, else pytesseract (same engine).
Field parsing is rule-based; per-field status is validation-based (OCR text gives no per-field confidence)."""
import difflib, os, re
from datetime import date
from .sig import parse_sig

# Local stand-in for the Health Canada DPD check (FR-08). Swap for DPD API lookups when online.
DRUG_REFERENCE = ["Metformin", "Lisinopril", "Atorvastatin", "Amoxicillin", "Penicillin V", "Levothyroxine",
                  "Amlodipine", "Salbutamol", "Omeprazole", "Pantoprazole", "Sertraline", "Ibuprofen", "Warfarin"]
FIELDS = ["patient", "patient_dob", "medication", "strength", "sig", "quantity", "refills", "prescriber", "date"]
SUPPORTED = {".png", ".jpg", ".jpeg", ".tif", ".tiff"}


def preprocess(path):
    """Median filter (speckle) -> upscale -> Otsu threshold -> deskew. Conservative: heavy processing damages text."""
    import cv2, numpy as np
    img = cv2.imread(path, cv2.IMREAD_GRAYSCALE)
    if img is None:
        raise ValueError("unreadable image")
    img = cv2.medianBlur(img, 3)
    img = cv2.resize(img, None, fx=1.5, fy=1.5, interpolation=cv2.INTER_CUBIC)
    _, img = cv2.threshold(img, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    ys, xs = np.where(img < 128)
    if len(xs) > 500:
        ang = cv2.minAreaRect(np.column_stack([xs, ys]).astype(np.float32))[-1]
        ang = ang - 90 if ang > 45 else ang
        if 0.5 < abs(ang) < 15:
            h, w = img.shape
            M = cv2.getRotationMatrix2D((w / 2, h / 2), ang, 1.0)
            img = cv2.warpAffine(img, M, (w, h), flags=cv2.INTER_CUBIC, borderValue=255)
    out = path + ".prep.png"
    cv2.imwrite(out, img)
    return out


def ocr_text(path, preprocess_image=True):
    p = preprocess(path) if preprocess_image else path
    try:
        import textract
        return textract.process(p, method="tesseract").decode("utf-8", "ignore")
    except ImportError:
        import pytesseract
        from PIL import Image
        return pytesseract.image_to_string(Image.open(p), config="--psm 6")


def _grab(text, labels, pattern=r"(.+)"):
    m = re.search(rf"(?:{labels})\s*[:.\-]?\s*{pattern}", text, re.I)
    return m.group(1).strip() if m else None


def parse_fields(text: str) -> dict:
    f = dict.fromkeys(FIELDS)
    f["patient"] = _grab(text, r"patient(?:\s*name)?|name|pt", r"([A-Za-z][A-Za-z .'-]+)")
    date_pattern = r"((?:19|20)\d{2})[-/.\s]+(\d{2})[-/.\s]+(\d{2})"
    dob_match = re.search(rf"(?:date\s+of\s+birth|birth\s+date|dob)\s*[:.\-]?\s*{date_pattern}", text, re.I)
    date_text = text
    if dob_match:
        f["patient_dob"] = "-".join(dob_match.groups())
        date_text = text[:dob_match.start()] + " " + text[dob_match.end():]
    rx = None
    lines = [line.strip() for line in text.splitlines()]
    for i, line in enumerate(lines):
        match = re.match(r"(?:drug|medication|medicine)\s*[:.\-]\s*(.+)", line, re.I)
        if match:
            rx = match.group(1).strip()
            break
        match = re.match(r"rx\s*[:.\-]?\s*(.*)", line, re.I)
        if match:
            rx = match.group(1).strip()
            if not rx:
                rx = next((candidate for candidate in lines[i + 1:] if candidate), None)
            break
    if rx:
        m = re.match(r"([A-Za-z][A-Za-z ]*?)\s+(\d+(?:\.\d+)?\s*(?:mg|mcg|g|ml)(?:/[A-Za-z]+)?)\b", rx, re.I)
        if m:
            num, unit = re.match(r"(\d+(?:\.\d+)?)\s*([a-z]+(?:/[a-z]+)?)", m.group(2), re.I).groups()
            f["medication"], f["strength"] = m.group(1).strip(), f"{num} {unit.lower()}"
        else:
            f["medication"] = rx
    f["sig"] = _grab(text, r"sig|directions", r"(.+)")
    f["quantity"] = _grab(text, r"qty|quantity|disp(?:ense)?|mitte", r"(\d+)")
    f["refills"] = _grab(text, r"refills?|rpt|repeats?", r"(\d+)")
    m = re.search(r"\bDr\.?\s+[A-Z][A-Za-z'-]+(?:\s+[A-Z][A-Za-z'-]+)?", text)
    f["prescriber"] = re.sub(r"^Dr\.?\s+", "Dr. ", m.group(0)) if m else None
    m = re.search(rf"\b(20\d{{2}})[-\s/.]+(\d{{2}})[-\s/.]+(\d{{2}})\b", date_text)   # ignore DOB; use prescription issue date
    f["date"] = f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else None
    return f


def validate(f: dict) -> dict:
    """Per-field status: ok | low_confidence | missing (FR-06)."""
    st = {}
    for k in FIELDS:
        v = f.get(k)
        if not v:
            st[k] = "missing"
            continue
        st[k] = "ok"
        if k == "medication":
            best = difflib.get_close_matches(v.title(), DRUG_REFERENCE, n=1, cutoff=0.0)
            ratio = difflib.SequenceMatcher(None, v.title(), best[0]).ratio() if best else 0
            if ratio < 0.85:
                st[k] = "low_confidence"
            elif ratio < 1.0:
                f[k] = best[0]
                st[k] = "low_confidence"  # auto-corrected: patient must confirm
        if k in ("date", "patient_dob"):
            try:
                date.fromisoformat(v)
            except ValueError:
                st[k] = "low_confidence"
        if k == "sig" and (parse_sig(v)["needs_review"] or (parse_sig(v)["dose"] or 0) > 2):
            st[k] = "low_confidence"
    return st


def extract(path: str) -> dict:
    if os.path.splitext(path)[1].lower() not in SUPPORTED:
        raise ValueError("unsupported file type")
    text = ocr_text(path)
    fields = parse_fields(text)
    if sum(1 for v in fields.values() if v) < 4:
        raise ValueError("image unreadable: please upload a clearer image")  # FR-03
    status = validate(fields)
    sig = parse_sig(fields["sig"]) if fields["sig"] else None
    return {"fields": fields, "status": status, "sig_structured": sig, "raw_text": text}
