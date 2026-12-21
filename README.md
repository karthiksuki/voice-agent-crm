# EspoCRM Voice Agent

A small voice app that drives the public EspoCRM demo in a real browser. You can ask it to create a contact or move an opportunity to another stage. It reads the page back after it saves, so you can see that the change stuck.

Live demo: https://espocrm-voice-agent.onrender.com/

The free Render instance sleeps after 15 minutes with no traffic. The first open after that takes about a minute.

## Run it on your machine

You need Docker and a free Gemini key from https://aistudio.google.com.

```bash
cp .env.example .env
```

Put the key in `.env` as `GEMINI_API_KEY`, then:

```bash
docker compose up -d --build
```

Open http://localhost:8000. Talk, or type. If you start speaking while it is talking, it stops and listens. The Take Control switch lets you click the CRM view yourself.

## Put it on Render

`render.yaml` is the blueprint. In the Render dashboard, choose New, then Blueprint, and point it at this repo. Set `GEMINI_API_KEY` when it asks for the env var.

The free instance has about 512 MB of RAM, so the blueprint keeps a single browser open (`MAX_SEATS=1`).

The one that is already up: https://espocrm-voice-agent.onrender.com/

## Put it on a Linux VM

Use this if you want it to stay awake. Any small Linux VM works. Open ports 80 and 443.

```bash
git clone https://github.com/karthiksuki/voice-agent-crm.git
cd voice-agent-crm
cp .env.example .env
```

In `.env`, set `GEMINI_API_KEY` and `DOMAIN`. If you do not have a domain, use the VM's public IP with sslip.io, for example `203.0.113.10.sslip.io`. Caddy requests a Let's Encrypt certificate for that name.

```bash
docker compose -f docker-compose.prod.yml up -d --build
```

Then share `https://` plus the domain you set.

## Using it

Create a contact by giving a first and last name. It fills the form, repeats the values, and saves after you say yes.

Move an opportunity by naming it and the stage you want. It picks the record from the list it can see, changes the stage, and checks the record afterward.

The Audit tab is the list of what it actually did in the session. Questions like "what did you just do?" are answered from that list.
