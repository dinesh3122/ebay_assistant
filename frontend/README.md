# Second Look frontend

The React dashboard sends the description, reference image, size, and ZIP code
to the FastAPI `POST /api/search` endpoint. It renders live listings, matching
and deal scores, market summary statistics, and the price histogram returned by
the Python services. The bundled image and initial description come from the
sanitized sample fixture in `tests/search/image.png` and are starter values;
you can replace the image and edit the description before searching. The
results view only shows listings with a match score of 50/100 or higher.

The browser only displays returned listing data. For negotiation, the user
enters one all-in target total. The deterministic agent runs against the local
mock seller, automatically accepting a seller counter only when its known
total is strictly below that target. Decision details, the decision trace, and
offer history start collapsed. No live eBay offer, acceptance, purchase, or
charge is made.

## Run locally

Start the backend from the directory containing the `ebay_negotiation_agent`
folder:

```bash
uvicorn ebay_negotiation_agent.api:app --reload --host 127.0.0.1 --port 8000
```

Then run the frontend from this directory:

```bash
npm install
npm run dev
```

Vite forwards `/api` and `/health` requests to the local backend on port 8000.
