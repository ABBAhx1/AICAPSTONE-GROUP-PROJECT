"""Synthetic prescription generator with ground-truth labels, layout/font/blur/rotation/noise variation.
Variants of one source prescription share a `source_id` and are kept in the same split (no leakage)."""
import json, os, random, sys
from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONTS = FONTS = [
    r"C:\Windows\Fonts\arial.ttf",
    r"C:\Windows\Fonts\times.ttf",
    r"C:\Windows\Fonts\cour.ttf",
    r"C:\Windows\Fonts\calibri.ttf"
]
PATIENTS = ["Jane Test", "Omar Sample", "Lin Demo", "Ava Mock", "Noah Trial", "Mia Fake"]
DRUGS = [("Metformin", ["500 mg", "850 mg"], "1 tab PO BID"), ("Lisinopril", ["10 mg", "20 mg"], "1 tab PO daily"),
         ("Atorvastatin", ["20 mg", "40 mg"], "1 tab PO qhs"), ("Amoxicillin", ["250 mg", "500 mg"], "1 cap PO TID"),
         ("Levothyroxine", ["50 mcg", "100 mcg"], "1 tab PO daily"), ("Sertraline", ["50 mg", "100 mg"], "1 tab PO daily"),
         ("Salbutamol", ["100 mcg"], "2 puffs INH q4h PRN"), ("Ibuprofen", ["200 mg", "400 mg"], "1 tab PO q6h PRN")]
PRESCRIBERS = ["Dr. Sample", "Dr. Demo", "Dr. Placeholder", "Dr. Fictional"]
LAYOUTS = [  # label sets: (patient, rx, sig, qty, refills, prescriber, date)
    ("Patient", "Rx", "Sig", "Qty", "Refills", "Prescriber", "Date"),
    ("Patient Name", "Medication", "Directions", "Quantity", "Repeats", "Physician", "Date Issued"),
    ("Name", "Drug", "Sig", "Disp", "Refills", "Prescribed by", "Dated")]


def make_label(rng, sid):
    drug, strengths, sig = rng.choice(DRUGS)
    return {"source_id": sid, "patient": rng.choice(PATIENTS), "medication": drug, "strength": rng.choice(strengths),
            "sig": sig, "quantity": str(rng.choice([20, 30, 60, 90])), "refills": str(rng.choice([0, 1, 2, 5])),
            "prescriber": rng.choice(PRESCRIBERS), "date": f"2026-{rng.randint(6,10):02d}-{rng.randint(1,28):02d}"}


def render(label, rng, out, blur=0.0, rotate=0.0, noise=0.0, layout=0):
    L = LAYOUTS[layout]
    font_path = rng.choice(FONTS)
    font_size = rng.choice([26, 30, 34])

    try:
      font = ImageFont.truetype(font_path, font_size)
    except OSError:
      font = ImageFont.load_default()
    img = Image.new("L", (900, 700), rng.randint(225, 255))
    d = ImageDraw.Draw(img)
    d.text((40, 30), "SAMPLE MEDICAL CLINIC (SYNTHETIC)", font=font, fill=40)
    lines = [f"{L[0]}: {label['patient']}", f"{L[1]}: {label['medication']} {label['strength']}", f"{L[2]}: {label['sig']}",
             f"{L[3]}: {label['quantity']}", f"{L[4]}: {label['refills']}", f"{L[5]}: {label['prescriber']}", f"{L[6]}: {label['date']}"]
    for i, t in enumerate(lines):
        d.text((50, 130 + i * 70), t, font=font, fill=rng.randint(0, 50))
    if noise:
        px = img.load()
        for _ in range(int(noise * 900 * 700)):
            px[rng.randrange(900), rng.randrange(700)] = rng.randint(0, 255)
    if rotate:
        img = img.rotate(rotate, expand=False, fillcolor=240)
    if blur:
        img = img.filter(ImageFilter.GaussianBlur(blur))
    img.save(out)


def main(n_sources=30, out_dir="data", seed=7):
    rng = random.Random(seed)
    os.makedirs(f"{out_dir}/images", exist_ok=True)
    rows = []
    conditions = [("clean", {}), ("blur", {"blur": 1.4}), ("rotate", {"rotate": 4}), ("noise", {"noise": 0.03}),
                  ("blur_rotate", {"blur": 1.2, "rotate": -3})]
    for s in range(n_sources):
        sid = f"S{s:03d}"
        label = make_label(rng, sid)
        split = "test" if s % 4 == 3 else "train"          # split by SOURCE -> no leakage
        for cname, kw in rng.sample(conditions, 3):
            path = f"{out_dir}/images/{sid}_{cname}.png"
            render(label, rng, path, layout=s % len(LAYOUTS), **kw)
            rows.append({**label, "image": path, "condition": cname, "split": split})
    json.dump(rows, open(f"{out_dir}/labels.json", "w"), indent=1)
    print(f"{len(rows)} images from {n_sources} sources -> {out_dir}")


if __name__ == "__main__":
    main(*(int(a) for a in sys.argv[1:2]))
