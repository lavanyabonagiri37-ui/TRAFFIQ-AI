# NEXUS AI Backend

This FastAPI backend receives a selected map coordinate and requests traffic speed from TomTom.

## 1. Install packages

Open a terminal in this `backend` folder and run:

```powershell
python -m pip install -r requirements.txt
```

## 2. Set your TomTom key safely

Create a file named `.env` in this folder by copying `.env.example`, then replace the placeholder with your own key.

Do not share `.env` or upload it to GitHub. The API key must remain in the backend, not in `frontend/app.js`.

## 3. Start the backend

Windows PowerShell:

```powershell
python -m uvicorn main:app --reload --port 8000
```

Open `http://127.0.0.1:8000/health` to check that the backend is running.

Note: To load `.env` automatically, the app needs `python-dotenv` and the following two lines near the top of `main.py`:
```python
from dotenv import load_dotenv
load_dotenv()
```
Add them immediately after the imports if you want the backend to read the `.env` file automatically.
