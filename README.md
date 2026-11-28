# Tool-Calling eBay Negotiation Agent

This is a fresh prototype of a buyer-side negotiation agent. The LLM plans by
calling tools; ordinary Python code owns the market calculations, negotiation
state, audit log, and price guardrails.

## Setup

From the repository root:

```bash
pip install -r requirements.txt
cp ebay_negotiation_agent/.env.example .env
```

Set `OPENAI_API_KEY` in `.env`. The default model is `gpt-4o-mini`.

## Run

Use the interactive seller:

```bash
python3 -m ebay_negotiation_agent.demo --seller human
```

Use the scripted seller for repeatable behavior:

```bash
python3 -m ebay_negotiation_agent.demo --seller mock
```

The agent does not automatically reject a seller counteroffer above the
buyer's ceiling. It stores the counteroffer as an active negotiation signal and
can continue sending lower offers within the ceiling. It cannot accept a price
above the ceiling unless the user explicitly increases the ceiling.

Seller-message classification is performed by a separate structured LLM judge
through the `extract_seller_signals` tool. It returns firmness, urgency,
willingness to negotiate, condition claims, constraints, potential bluff, and
confidence. The negotiation planner uses those signals as evidence; hard
budget and state rules remain deterministic.

## Tool groups

Read tools retrieve state, market statistics, deal assessments, history, and
seller signals. Action tools send offers, accept eligible counters, ask the
user for input, record strategy notes, and close the simulation.
