# EspoCRM Voice Agent

A voice-driven AI agent that operates [EspoCRM's public demo](https://demo.us.espocrm.com/) live through a real browser.

## What it does
- **Talk to it:** Universal browser voice capture (`MediaRecorder` + Web Audio VAD → native Gemini audio) with a Three.js 3D presence orb (`UnrealBloomPass` + real-time mic reactivity) and a `shadcn/ui` Voice Studio interface.
- **Complete the task:** Supports **Create & Verify Contact** and **Move Opportunity Pipeline Stage**, reading values back from the live DOM to verify persistence.
- **Interrupt it:** True barge-in cancels in-flight speech and browser work, invalidates prior confirmation tokens on any edit, and answers *"What did you just do?"* strictly from the grounded Audit Ledger.
- **Take Control:** Evaluators can toggle **Take Control** to click directly inside the live streamed EspoCRM browser and inspect saved records.

## Local Run

```bash
cp .env.example .env
# Add your free GEMINI_API_KEY from https://aistudio.google.com

docker compose up -d --build
# Open http://localhost:8000
```

## Free Public Deployment (Render, no card or VM)

`render.yaml` is a Render Blueprint that builds the same Dockerfile on the free web plan, with HTTPS and `wss://` included.

1. Push this repo to GitHub (branch `dev`).
2. In Render: **New → Blueprint** → select the repo → branch `dev`.
3. When prompted, set `GEMINI_API_KEY` (free key from AI Studio).
4. Share the URL Render gives you.

**Live demo:** https://espocrm-voice-agent.onrender.com/

Notes: free instances sleep after 15 minutes idle (first load takes about a minute) and have about 512 MB RAM, so the blueprint runs one browser seat (`MAX_SEATS=1`).

## Free Always-On Deployment (Linux VM + Caddy Automatic HTTPS)

Deploy to any **Always-Free Linux VM** (e.g., Oracle Cloud Always-Free 24 GB RAM ARM VM) with automatic free Let's Encrypt HTTPS + WebSockets via Caddy:

1. Open ports **80** and **443** in your VM firewall / security list.
2. Clone the repo and create `.env`:
   ```bash
   git clone -b dev https://github.com/karthiksuki/voice-agent-crm.git
   cd voice-agent-crm
   cp .env.example .env
   # Set GEMINI_API_KEY and DOMAIN=<your-domain-or-VM-IP.sslip.io>
   ```
   > **Tip (no domain needed):** If your VM's public IP is `203.0.113.10`, set `DOMAIN=203.0.113.10.sslip.io` — `sslip.io` resolves it for free and Caddy automatically provisions a valid Let's Encrypt HTTPS certificate.
3. Launch the production stack:
   ```bash
   docker compose -f docker-compose.prod.yml up -d --build
   ```
4. Share `https://<your-domain-or-VM-IP.sslip.io>` — HTTPS and `wss://` WebSockets work out of the box for Chrome/Firefox/Edge microphone permissions.
