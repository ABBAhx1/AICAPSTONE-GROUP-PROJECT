# Wellspring Pharmacy demo

## Run the complete app from one terminal

The local runner serves the built web interface and runs the API on the same address. It uses Python's standard library; Node, FastAPI, and Uvicorn are not needed at runtime.

From the project folder in VS Code PowerShell, run:

```powershell
.\.venv\Scripts\python.exe run.py
```

Then open <http://127.0.0.1:8000>. Sign in as `patient1` or `rph1` to try the patient and pharmacist workflows. Press **Ctrl+C** in the terminal to stop the app.

The UI build is included in `frontend/dist`. To rebuild it after changing the frontend, run `npm run build` from `frontend` (Node is only needed for this optional development step).

The PMS is seeded from the ground-truth labels for the bundled `RX0000`–`RX0029` and `S000`–`S029` sample prescriptions. The generated RX samples include patient date of birth, which the agent uses with the name to distinguish fictional patients who share a name.

## First-time setup on a new computer

The included `.venv` works for this project. If creating a fresh environment, install the image/OCR dependencies from `requirements-local.txt`. Prescription image reading also requires the Tesseract OCR executable to be available on your system PATH. No FastAPI or Node installation is needed to run the app.

## Developer mode (optional)

For hot reload while editing, use two VS Code terminals:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.api:app --reload
```

```powershell
cd frontend
npm run dev
```

The development UI is at <http://localhost:5173>; the API is at <http://localhost:8000/docs>.
