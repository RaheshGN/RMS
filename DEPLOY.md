# Deploying Ayya Mess to AWS (EC2, single instance)

This puts everything on one small EC2 instance: nginx serves the frontend
HTML and reverse-proxies `/api/*` to the Flask backend (run by gunicorn,
kept alive by systemd). Same origin for both, so there's no CORS/domain
juggling and no manual edit needed in the frontend's `API_BASE`.

Estimated cost: a `t3.micro`/`t3.small` is plenty for a single restaurant
and is within (or close to) the AWS free tier.

## 0. What you're deploying

```
ayya-mess/
├── backend/
│   ├── app.py
│   ├── printer.py
│   ├── requirements.txt
│   ├── .env.example      → copy to .env on the server, fill in values
│   └── DEPLOY.md          (this file)
├── frontend/
│   └── ayya-mess.html
├── nginx/
│   └── ayya-mess.conf     → goes to /etc/nginx/sites-available/
└── systemd/
    └── ayya-mess.service  → goes to /etc/systemd/system/
```

## 1. Launch the EC2 instance

1. EC2 → Launch instance.
2. AMI: **Ubuntu Server 24.04 LTS**.
3. Type: `t3.micro` (free-tier eligible) or `t3.small` if you want more
   headroom.
4. Key pair: create/select one — you'll need it to SSH in.
5. Network settings → Edit security group, allow:
   - **SSH (22)** from "My IP" (not 0.0.0.0/0 — keep this locked to you)
   - **HTTP (80)** from anywhere
   - **HTTPS (443)** from anywhere (needed once you add TLS in step 5)
6. Storage: the default 8 GB is fine (SQLite + app code is tiny).
7. Launch. Note the instance's **public IPv4 address**.

If you have a domain, point an **A record** at that public IP now (DNS
propagation can take a while, so starting it early saves you waiting
later). If not, you can do everything below with just the IP and add a
domain afterwards.

## 2. Connect and install system packages

```bash
ssh -i /path/to/your-key.pem ubuntu@<EC2_PUBLIC_IP>

sudo apt update
sudo apt install -y python3-venv python3-pip nginx
```

## 3. Upload the app and set up the backend

From your own machine (not the EC2 box), upload the whole `ayya-mess/`
folder:

```bash
scp -i /path/to/your-key.pem -r ayya-mess ubuntu@<EC2_PUBLIC_IP>:/home/ubuntu/
```

Back on the EC2 instance:

```bash
cd /home/ubuntu/ayya-mess/backend
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
nano .env
```

In `.env`, at minimum:
- Generate and set `API_KEY` (`python -c "import secrets; print(secrets.token_hex(32))"`)
- Leave `FLASK_DEBUG=0`
- Leave `ALLOWED_ORIGIN=*` for now — you can tighten it to your real
  domain in step 6, after everything's confirmed working
- Set `PRINTER_MODE` (`file` is fine until a physical printer is wired up)

Quick sanity check the app starts and the DB gets created:

```bash
python app.py
# Ctrl+C once you see "Ayya Mess backend starting..." — init_db() will
# have created ayya_mess.db next to app.py. gunicorn (next step) will
# reuse the same DB file.
```

## 4. Run the backend as a service (gunicorn + systemd)

```bash
sudo cp /home/ubuntu/ayya-mess/systemd/ayya-mess.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now ayya-mess
sudo systemctl status ayya-mess       # should show "active (running)"
curl http://127.0.0.1:5000/api/health # {"status": "ok"}
```

If it doesn't start, check `sudo journalctl -u ayya-mess -f` — the most
common causes are a wrong path in the `.service` file or the venv not
having gunicorn installed.

## 5. Serve the frontend + reverse-proxy the API (nginx)

```bash
sudo cp /home/ubuntu/ayya-mess/nginx/ayya-mess.conf /etc/nginx/sites-available/ayya-mess
sudo nano /etc/nginx/sites-available/ayya-mess
# replace ayyamess.example.com with your real domain, or delete the
# server_name line to just use the instance's IP for now

sudo ln -s /etc/nginx/sites-available/ayya-mess /etc/nginx/sites-enabled/
sudo rm -f /etc/nginx/sites-enabled/default   # remove nginx's default site
sudo nginx -t                                  # test the config
sudo systemctl reload nginx
```

Visit `http://<EC2_PUBLIC_IP>/` (or your domain) — you should see the
Ayya Mess role gate. The frontend's `API_BASE` auto-detects it isn't on
`localhost` and calls `/api/...` on the same origin, which nginx forwards
to gunicorn — no frontend edit needed.

### HTTPS (do this before going live for real customers)

```bash
sudo apt install -y certbot python3-certbot-nginx
sudo certbot --nginx -d ayyamess.example.com
```

Certbot edits the nginx config to add the HTTPS listener and sets up
auto-renewal. Requires a real domain pointed at the instance (step 1).

## 6. Lock down API_KEY / CORS now that it's live

Now that you've confirmed everything works:

- In `.env`, set `ALLOWED_ORIGIN=https://ayyamess.example.com` (your real
  origin, HTTPS since step 5), instead of `*`.
- In `ayya-mess.html`, find `const API_KEY = '';` and set it to the same
  value you put in `.env`'s `API_KEY`, so the frontend's requests carry
  the header the backend now requires.
- Re-upload the changed `ayya-mess.html` (`scp` it over the old one — no
  server restart needed, nginx just serves the new file), and restart the
  backend to pick up the `.env` change:
  ```bash
  sudo systemctl restart ayya-mess
  ```

## 7. Ongoing: deploying a change

```bash
# from your own machine
scp -i your-key.pem backend/app.py backend/printer.py ubuntu@<IP>:/home/ubuntu/ayya-mess/backend/
scp -i your-key.pem frontend/ayya-mess.html ubuntu@<IP>:/home/ubuntu/ayya-mess/frontend/

# on the EC2 instance, only needed if backend/*.py changed:
sudo systemctl restart ayya-mess
```

Frontend-only changes need no restart — nginx serves the file directly.

## 8. Backups

The whole database is one file:

```bash
scp -i your-key.pem ubuntu@<IP>:/home/ubuntu/ayya-mess/backend/ayya_mess.db ./ayya_mess-backup-$(date +%F).db
```

Worth putting on a cron job (`crontab -e` on the instance) piping to S3
if you want off-box backups — ask if you'd like that script written.

## Alternative: frontend on S3 + CloudFront instead

If you'd rather not serve the HTML from the same EC2 box (e.g. you want a
CDN in front of it), you can upload `ayya-mess.html` to an S3 bucket with
static website hosting (or behind CloudFront) and point `API_BASE` in the
HTML at `https://ayyamess.example.com/api` explicitly instead of relying
on same-origin `/api`. You'd then need `ALLOWED_ORIGIN` on the backend set
to the S3/CloudFront origin (not `*`) so the browser's CORS check passes.
This is more moving parts for very little benefit at this scale — the
single-instance nginx setup above is the recommended path unless you
already have other reasons to want S3/CloudFront.
