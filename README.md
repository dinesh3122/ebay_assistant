# eBay Clothing Search and Negotiation Prototype

This project pairs direct eBay Browse search with a React dashboard and a
local, deterministic negotiation simulation. The active FastAPI/UI flow uses
the local `MockOfferApi` and seller model; it does not send live eBay offers,
acceptances, purchases, or charges.

Negotiation uses one all-in target total. Buyer offers stay strictly below the
target and the current seller price. The mock automatically accepts a seller
counter only when its known total is strictly below the target. Unknown
shipping or tax is kept unknown and can pause the simulation. The progress bar
is visible by default; offer history and decision details are expandable.

## Run locally

From the directory containing the `ebay_negotiation_agent` package:

```bash
pip install -r ebay_negotiation_agent/requirements.txt
cp ebay_negotiation_agent/.env.example .env
uvicorn ebay_negotiation_agent.api:app --reload --host 127.0.0.1 --port 8000
```

In a second terminal, from the same parent directory:

```bash
cd ebay_negotiation_agent/frontend
npm install
npm run dev
```

Vite forwards `/api` and `/health` requests to the local backend on port 8000.
See [frontend/README.md](frontend/README.md) for the dashboard details and
[`notes for ai/NEGOTIATION_AGENT_PLAN.md`](notes%20for%20ai/NEGOTIATION_AGENT_PLAN.md)
for the phase plan and current status.

The older tool-calling agent in `negotiate/agent.py` and `demo.py` is retained
as a prototype reference; it is not used by the active HTTP/UI negotiation
path.
