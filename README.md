---
title: EspoCRM Voice Agent
emoji: 🎙️
colorFrom: blue
colorTo: indigo
sdk: docker
app_port: 7860
---

# EspoCRM Voice Agent

A voice-driven AI agent that operates [EspoCRM's public demo](https://demo.us.espocrm.com/) live through a real browser.

## What it does
- **Talk to it:** Full-duplex voice session (Web Speech API) with a Three.js 3D presence orb (`UnrealBloomPass` + real-time mic reactivity) and a `shadcn/ui` Voice Studio interface.
- **Complete the task:** Supports **Create & Verify Contact** and **Move Opportunity Pipeline Stage**, reading values back from the live DOM to verify persistence.
- **Interrupt it:** True barge-in cancels in-flight speech and browser work, invalidates prior confirmation tokens on any edit, and answers *"What did you just do?"* strictly from the grounded Audit Ledger.
- **Take Control:** Evaluators can toggle **Take Control** to click directly inside the live streamed EspoCRM browser and inspect saved records.

## Local Run

```bash
cp .env.example .env
# Add your free GEMINI_API_KEY from https://aistudio.google.com

docker compose up --build
# Open http://localhost:8000
```

## Free Always-On Cloud Deployment (Hugging Face Spaces — 16 GB RAM Free)

This repository is pre-configured for **Hugging Face Spaces (Docker SDK)** with root `Dockerfile` and `app_port: 7860`:

1. Create a new Space at [huggingface.co/new-space](https://huggingface.co/new-space) → select **Docker** (Blank) and **CPU Basic (Free — 16 GB RAM, 2 vCPU)**.
2. In your Space **Settings → Variables and secrets → New secret**, add:
   - `GEMINI_API_KEY` = your free Google AI Studio key
   - Optional variable: `MAX_SEATS=2`
3. Push this repo to your Space remote:
   ```bash
   git remote add hf https://huggingface.co/spaces/<your-username>/<your-space-name>
   git push hf dev:main
   ```
4. Once built (~3 min), your live HTTPS demo URL is `https://<your-username>-<your-space-name>.hf.space` (HTTPS + WebSockets included so Chrome microphone permissions work automatically).
