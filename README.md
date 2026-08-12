<<<<<<< HEAD
# Ayya Mess — deployment package

```
ayya-mess/
├── backend/
│   ├── app.py              Flask API (orders + customer accounts, SQLite)
│   ├── printer.py          Receipt printing (network/USB/file)
│   ├── requirements.txt
│   ├── .env.example        Copy to .env on the server, fill in values
│   └── DEPLOY.md           Full AWS (EC2) walkthrough — start here
├── frontend/
│   └── ayya-mess.html      The whole frontend (single file)
├── nginx/
│   └── ayya-mess.conf      Serves the frontend + reverse-proxies /api
└── systemd/
    └── ayya-mess.service   Keeps the backend running as a service
```

## Local testing (before touching AWS)

```bash
cd backend
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env      # defaults are fine for local testing
python app.py
```

This starts the API on `http://localhost:5000`. Then open
`frontend/ayya-mess.html` directly in a browser (double-click it, or
`python3 -m http.server` from inside `frontend/`) — it auto-detects
`localhost` and points itself at `http://localhost:5000/api`.

## Deploying to AWS

See **[`backend/DEPLOY.md`](backend/DEPLOY.md)** for the full step-by-step
walkthrough (EC2 + nginx + gunicorn/systemd + HTTPS). Short version: one
EC2 instance runs both nginx (serving `frontend/ayya-mess.html` and
reverse-proxying `/api/*`) and the Flask backend (via gunicorn, kept
alive by the included systemd unit) — same origin for both, so the
frontend needs zero manual edits after deploy.

## API reference

| Method | Path                          | Purpose                                   |
|--------|-------------------------------|--------------------------------------------|
| GET    | `/api/health`                 | Liveness check                             |
| GET    | `/api/orders`                 | All orders, newest first                   |
| GET    | `/api/orders/<id>`            | One order                                  |
| PUT    | `/api/orders/<id>`            | Create or overwrite an order (upsert)      |
| DELETE | `/api/orders/<id>`            | Remove an order                            |
| POST   | `/api/orders/<id>/print`      | Print that order's receipt                 |
| POST   | `/api/customers/register`     | Create a customer account                  |
| POST   | `/api/customers/login`        | Log a customer in                          |
| GET    | `/api/customers`              | All customers' personal details (Data role)|

There's deliberately just one write endpoint for orders (`PUT`, upsert).
The frontend computes the *result* of confirming, flagging an item
unavailable, replacing an item, etc. exactly like it did with
localStorage — it just also sends the resulting order object to this
endpoint afterwards, and every other client (Master's screen, the
customer's phone) picks it up on its next poll (every 3 seconds).

### Printing

```bash
curl -X POST http://localhost:5000/api/orders/<id>/print \
     -H "Content-Type: application/json" -d '{}'
```

Optional body to override the configured printer for that one call:
```json
{ "mode": "network", "ip": "192.168.1.60", "port": 9100 }
```

Configure the default via environment variables — see `.env.example`.
With no printer connected yet, leave `PRINTER_MODE=file` (the default):
receipts are written as text files into `printed_receipts/` so you can
verify the layout before wiring up hardware.

## Security notes

- Set `API_KEY` in `.env` before exposing this to the internet — with it
  unset, anyone who can reach `/api/*` can read and write every order and
  every customer's personal details, no login required.
- `customers.password` is stored as plain text (matching the simplicity
  of the hardcoded Master/Bill/Data role passwords elsewhere in this
  app) — swap in real password hashing (e.g. `werkzeug.security`) before
  this holds real customer accounts beyond a small internal pilot.
- SQLite is fine for a single restaurant's traffic. If you outgrow it,
  swapping the `sqlite3` calls in `app.py` for Postgres is a contained
  change — the route logic and JSON shapes don't need to move.
"# RMS" 
=======
# RMS
RESTAURANT MANAGEMENT SYSTEM
>>>>>>> b7c2e5e126f6a03fda6a11d62c0b933904345b65
