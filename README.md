# eBay Clothing Search and Negotiation Demo

This project has a React dashboard and FastAPI backend for searching eBay clothing and negotiating with a local seller simulation. Negotiation decisions are made by an OpenAI Agents SDK agent; deterministic tools enforce its price, availability, authorization, and offer-count limits. The seller and Offer API are local mocks. The app never sends a real eBay offer, acceptance, purchase, or charge.

## Credentials at a glance

| Flow | Required credentials |
|---|---|
| Frozen demo search | None |
| Agent negotiation in demo or live search | `OPENAI_API_KEY` |
| Live eBay search | `EBAY_APP_ID` and `EBAY_CERT_ID` from an eBay Developer application |
| Optional Cohere text embeddings | `COHERE_API_KEY` |

The dashboard search demo works without eBay or OpenAI credentials. Starting an agent negotiation requires an OpenAI API key. Live search requires registration for an [eBay Developers Program account](https://developer.ebay.com/) and a Production application keyset. OpenAI and eBay credentials belong in the backend `.env` file or server environment only.

## Get the repository

Run these commands from the directory where you want the project folder:

```bash
git clone https://github.com/dinesh3122/ebay_assistant.git ebay_negotiation_agent
```

To update an existing clone from `main`:

```bash
git -C ebay_negotiation_agent pull origin main
```

## Start a credential-free demo search

From the directory containing `ebay_negotiation_agent`:

```bash
cd ebay_negotiation_agent
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp -n .env.example .env
EBAY_DEMO_MODE=true python -m uvicorn ebay_negotiation_agent.api:app --reload --host 127.0.0.1 --port 8000
```

In a second terminal:

```bash
cd ebay_negotiation_agent/frontend
npm install
npm run dev
```

Open the local URL printed by Vite, usually <http://localhost:5173>. This search mode replays the same frozen 40-listing snapshot regardless of the search fields. The API discloses the snapshot's captured query and ZIP. The app loads [`frontend/src/data/ebay_image_search_snapshot.json`](frontend/src/data/ebay_image_search_snapshot.json); the starter image is [`frontend/src/assets/search-reference.png`](frontend/src/assets/search-reference.png). Both files are tracked by Git. Listing photos use eBay's public image CDN, so they need internet access.

## Enable agent negotiation in demo mode

Add your OpenAI key to `ebay_negotiation_agent/.env`:

```dotenv
OPENAI_API_KEY=your_openai_api_key
OPENAI_MODEL=gpt-4o-mini
```

Restart the backend with `EBAY_DEMO_MODE=true`. Search still uses the frozen snapshot and does not call eBay. The OpenAI Agents SDK uses the key only for negotiation. If it is absent, the UI reports that negotiation could not start and sends no offer.

The agent must inspect the supplied Market Intelligence report before offering. It then chooses routine simulated offers, while Python guardrails enforce the all-in target, live or saved availability, five-offer limit, and automatic acceptance only for eligible below-target simulated counters. Repeated or slowing seller counters require a fresh strategy review. A user pause offers reason-specific choices and resumes in a new bounded SDK run with the same negotiation state.

## Run live eBay search

Register for the [eBay Developers Program](https://developer.ebay.com/), create an application keyset, and copy its Production App ID (Client ID) and Cert ID (Client Secret). Add these to `ebay_negotiation_agent/.env`:

```dotenv
EBAY_DEMO_MODE=false
EBAY_APP_ID=your_production_app_id
EBAY_CERT_ID=your_production_cert_id
EBAY_ENVIRONMENT=production
OPENAI_API_KEY=your_openai_api_key
OPENAI_MODEL=gpt-4o-mini
```

The eBay Cert ID is private. Restart the backend:

```bash
cd ebay_negotiation_agent
source .venv/bin/activate
EBAY_DEMO_MODE=false python -m uvicorn ebay_negotiation_agent.api:app --reload --host 127.0.0.1 --port 8000
```

Start the frontend in a second terminal using the commands above. The live API defaults to Production; to use Sandbox, provide Sandbox App ID and Cert ID values and set `EBAY_ENVIRONMENT=sandbox`.

## Optional matching providers

`COHERE_API_KEY` enables Cohere text embeddings and is optional. BM25 text matching and the configured ResNet-10 image encoder provide the remaining signals. Install the extra image dependencies from the project directory if needed:

```bash
python -m pip install -r requirements-image.txt
```

The ResNet checkpoint downloads on first use, so the first live image search needs internet access.

## More detail

- [Frontend behavior and startup](frontend/README.md)
- [Current negotiation agent plan and phase status](notes%20for%20ai/NEGOTIATION_AGENT_PLAN.md)
- [Current architecture](notes%20for%20ai/ARCHITECTURE.md)
