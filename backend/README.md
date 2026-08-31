# PulseBet backend

```bash
pip install -r requirements.txt
python generate_demo.py
uvicorn app.main:app --reload
```

The demo account is `demo` with 100,000 virtual credits. The replay starts automatically at 12x and can be controlled through the replay REST endpoints.
