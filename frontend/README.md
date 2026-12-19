# Second Look frontend

The React dashboard sends the editable description, a reference image, size,
and ZIP code to the FastAPI `POST /api/search` endpoint. It always sends an
image: the selected file or the bundled default. The backend also accepts
text-only requests, but the current dashboard does not expose that flow. The
default image is `src/assets/search-reference.png`; the starting description,
size, and ZIP come from `src/data/ebay_image_search_snapshot.json`. You can
replace the image and edit the description before searching. The results view
filters out listings with a match score below 50/100.

Search results come from the configured data mode. Demo mode replays the same
saved 40-listing eBay Browse snapshot regardless of the submitted description,
image, size, or ZIP, and the results page shows the snapshot's captured query
and ZIP. Listing photos may load from eBay's public image CDN. Live mode uses
the eBay Browse service.

The frontend renders listing and market data returned by the API. For
negotiation, the user enters and confirms one target total. The OpenAI Agents
SDK agent chooses routine actions and offer prices against the seeded
probabilistic local seller; deterministic Python tools enforce the target,
availability, authorization, and five-offer limit. The mock Offer API makes no
live eBay offer, acceptance, purchase, or charge. With known shipping and tax,
the agent accepts a seller counter only when its all-in total is strictly below
the target. If either cost is unknown, the simulation compares item price with
the target and keeps the all-in total unavailable; this fallback does not
guarantee the eventual all-in total is below target. Negotiation requires
`OPENAI_API_KEY`; demo search itself does not. The API accepts negotiation
starts only for listings with the `BEST_OFFER` buying option and permits one
active negotiation across the running API instance.

Decision details, the nested decision trace, and offer history start collapsed.
If the agent pauses, the UI shows only the choices allowed for that reason.
Resuming starts a fresh bounded SDK run with the same negotiation state.

## Run locally

From the directory containing the `ebay_negotiation_agent` folder, install the
backend dependencies and copy the example configuration. The example enables
credential-free demo mode. If `.env` already exists, set
`EBAY_DEMO_MODE=true` in it instead of replacing it.

```bash
pip install -r ebay_negotiation_agent/requirements.txt
cp -n ebay_negotiation_agent/.env.example ebay_negotiation_agent/.env
uvicorn ebay_negotiation_agent.api:app --reload --host 127.0.0.1 --port 8000
```

No eBay credentials are needed in demo mode. Set `EBAY_DEMO_MODE=false` to use
live search; live mode requires `EBAY_APP_ID` and `EBAY_CERT_ID`.

Then run the frontend from this directory:

```bash
npm install
npm run dev
```

Vite forwards `/api` and `/health` requests to the local backend on port 8000.
