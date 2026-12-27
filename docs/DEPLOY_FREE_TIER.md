# Level 1 — Free-Tier EU Frankfurt Deployment Guide ($0/month Live Sales Demo)

This guide deploys **CommercePilot AI** with HTTPS and a shareable live demo URL at **$0/month** using three generous free tiers hosted in Europe (Frankfurt):

| Component | Free Platform | Region | Why This Choice |
| --- | --- | --- | --- |
| **PostgreSQL 16** | **Neon Free Tier** | EU Central (Frankfurt) | Never expires after 30 days (unlike Render Free Postgres), supports PostgreSQL 16 + RLS |
| **FastAPI + Embedded Worker** | **Render Free Web Service** | EU Frankfurt | Free HTTPS backend; runs `EMBEDDED_WORKER_ENABLED=true` so you don't need a paid worker dyno |
| **Next.js Dashboard** | **Vercel Hobby (Free)** | Global Edge CDN | Instant HTTPS, never sleeps, proxies `/backend/*` to Render so auth cookies stay same-origin |

> **Free-Tier Demo Caveat**: Render Free Web Services sleep after 15 minutes of inactivity (~30–45s cold start on first click). **Fix**: Open `https://<your-api>.onrender.com/health` 1 minute before every client sales call (or add a free 10-minute ping on UptimeRobot / cron-job.org). Upgrade to a \$7–\$20/mo paid instance once your first client pays!

---

### Step 1: Push Your Code to GitHub
Create a private GitHub repository (e.g., `commerce-pilot-ai`) and push from PowerShell:
```powershell
cd d:\commerce-pilot
git add .
git commit -m "CommercePilot AI International Edition - ready for EU free-tier deploy"
git branch -M main
git remote add origin https://github.com/<YOUR_USERNAME>/commerce-pilot-ai.git
git push -u origin main
```

---

### Step 2: Create Free PostgreSQL 16 Database on Neon (EU Frankfurt)
1. Sign up free at **https://neon.tech** → **New Project**.
2. Name: `commercepilot` | Region: **Europe (Frankfurt) — `aws-eu-central-1`** | Postgres **16**.
3. Copy the **Pooled / Direct Connection String** (starts with `postgresql://neondb_owner:...neon.tech/neondb?sslmode=require`).
   *(Note: CommercePilot automatically normalizes `postgresql://` to `postgresql+psycopg://`!)*

---

### Step 3: Deploy FastAPI + Embedded Worker on Render (EU Frankfurt)
1. Sign up free at **https://render.com** → **New + → Blueprint** (connect your GitHub repo).
2. Render automatically detects `render.yaml` (`region: frankfurt`, `plan: free`, `EMBEDDED_WORKER_ENABLED=true`).
3. Paste these environment variables when prompted:
   - `DATABASE_URL` = your Neon connection string
   - `DATABASE_ADMIN_URL` = your Neon connection string
   - `DEMO_SEED_PASSWORD` = choose a strong demo password (e.g. `DemoPilot2026!`) so you can sign in immediately without needing Render's paid Shell tab
   - `PUBLIC_BASE_URL` = `https://<your-vercel-app>.vercel.app` (update after Step 4)
   - `CORS_ORIGINS` = `https://<your-vercel-app>.vercel.app`
4. Click **Apply**. Render will install Python deps, run `alembic upgrade head`, seed **Northgate Apparel UK (GBP)** and **Atelier Nord Berlin (EUR)** with your chosen demo password, and print your live API URL (e.g., `https://commercepilot-api.onrender.com`).

---

### Step 4: Deploy Next.js Dashboard on Vercel (Free)
1. Sign up free at **https://vercel.com** → **Add New → Project** → import your GitHub repo.
2. Set **Root Directory** to `apps/web`.
3. Add two Environment Variables:
   - `API_INTERNAL_URL` = `https://commercepilot-api.onrender.com` *(your Render URL from Step 3)*
   - `NEXT_PUBLIC_API_URL` = `/backend`
   *(Because `next.config.ts` rewrites `/backend/*` to your Render API, login cookies are 100% same-origin—zero CORS or Safari cookie blocking!)*
4. Click **Deploy**.
5. Copy your live Vercel URL (e.g. `https://commercepilot-demo.vercel.app`) back into Render's `PUBLIC_BASE_URL` and `CORS_ORIGINS` env vars, and trigger one redeploy on Render.

---

### Step 5: Verify Your Live Demo URL
1. Visit `https://commercepilot-api.onrender.com/ready` → confirms `{"status":"ready","database":"connected"}`.
2. Visit `https://<your-vercel-app>.vercel.app/login` → sign in with your UK Owner credentials and run the 2-minute walkthrough from `docs/DEMO_SCRIPT.md`!
