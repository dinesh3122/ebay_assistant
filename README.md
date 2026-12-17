# eBay Clothing Search and Negotiation Demo

This repository contains a React dashboard and FastAPI backend for searching
eBay clothing and running a local seller negotiation simulation. The demo uses
saved search results; it does not send real eBay offers, acceptances, or
purchases.

## Run the demo

The demo needs Python, Node.js/npm, and an internet connection for the browser
to load listing photos. It does **not** need eBay, Cohere, or OpenAI API keys.

### Get or update the repository

Run these from the directory where you want the repository folder to live.
For a first-time setup:

```bash
git clone https://github.com/dinesh3122/ebay_assistant.git ebay_negotiation_agent
```

To update an existing clone:

```bash
git -C ebay_negotiation_agent pull origin main
```

The startup commands below assume your terminal is in the directory that
contains the `ebay_negotiation_agent` folder.

### 1. Set up and start the backend

```bash
python3 -m venv ebay_negotiation_agent/.venv
source ebay_negotiation_agent/.venv/bin/activate
python -m pip install -r ebay_negotiation_agent/requirements.txt
cp -n ebay_negotiation_agent/.env.example ebay_negotiation_agent/.env
```

The example configuration enables `EBAY_DEMO_MODE=true`. If `.env` already
exists, keep it. Start the backend in the first terminal:

```bash
EBAY_DEMO_MODE=true python -m uvicorn ebay_negotiation_agent.api:app --reload --host 127.0.0.1 --port 8000
```

### 2. Start the dashboard

Open a second terminal in the same parent directory and run:

```bash
cd ebay_negotiation_agent/frontend
npm install
npm run dev
```

Open the local URL printed by Vite, usually <http://localhost:5173>.

The demo always returns the same frozen set of 40 listings, regardless of the
search fields you enter. The results page shows the captured query and ZIP.
The backend loads the checked-in [demo dataset JSON](frontend/src/data/ebay_image_search_snapshot.json).
The starter search image is [here](frontend/src/assets/search-reference.png).
Both files are tracked by Git and are not ignored by `.gitignore`; keep them
in the repo for the demo to work. Listing photos load from eBay's public image
CDN, so the demo is not fully offline.

## Run live eBay search

Live search requires Production eBay credentials. First, [register for the eBay
Developers Program](https://developer.ebay.com/), create an application
keyset, and copy its Production **App ID (Client ID)** and **Cert ID (Client
Secret)**. eBay's [credential setup guide](https://developer.ebay.com/api-docs/static/oauth-credentials.html)
shows where to find them. Keep the Cert ID private.

Add the credentials to `ebay_negotiation_agent/.env`:

```dotenv
EBAY_APP_ID=your_production_app_id
EBAY_CERT_ID=your_production_cert_id
EBAY_ENVIRONMENT=production
```

Start the backend in the first terminal from the same parent directory:

```bash
EBAY_DEMO_MODE=false python -m uvicorn ebay_negotiation_agent.api:app --reload --host 127.0.0.1 --port 8000
```

In a second terminal, start the dashboard with the same commands as the demo:

```bash
cd ebay_negotiation_agent/frontend
npm install
npm run dev
```

The API defaults to Production. For Sandbox, use Sandbox App ID and Cert ID
values in `.env` and set `EBAY_ENVIRONMENT=sandbox`.

## Credentials and optional matching

| Use | Required credentials | Notes |
|---|---|---|
| Saved demo | None | The backend makes no eBay API calls. |
| Live eBay search | `EBAY_APP_ID`, `EBAY_CERT_ID` | Requires an eBay Developers Program account and a Production application keyset. |
| Cohere text matching | `COHERE_API_KEY` | Optional. Without it, matching still uses BM25 and, when image dependencies are installed, ResNet-10. |
| OpenAI prototype tools | `OPENAI_API_KEY` | Only for the older tool-calling agent and seller-message judge; the active dashboard does not use it. |

`COHERE_API_KEY` enables Cohere embeddings and is optional. ResNet-10 image
matching uses a public pretrained checkpoint, not an API key. To enable it for
live image searches, install the additional image dependencies once from the
parent directory:

```bash
python -m pip install -r ebay_negotiation_agent/requirements-image.txt
```

The checkpoint downloads on first use, so that first live image search needs
internet access. `OPENAI_API_KEY` is not required for the active FastAPI and
React app; it is retained for prototype code only.

## How the demo negotiation works

Negotiation uses a deterministic offer policy and strategy with a seeded,
probabilistic local seller. It is replayable and does not contact eBay's offer
or purchase APIs. The user sets one target total; when shipping or tax is
unknown, the simulation compares item price and keeps the all-in total marked
unknown.

See [frontend/README.md](frontend/README.md) for dashboard behavior and
[the negotiation plan](notes%20for%20ai/NEGOTIATION_AGENT_PLAN.md) for phase
status and remaining work.
