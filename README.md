# eBay Negotiation Agent

A dependency-free prototype of a market-research-driven buyer agent. It uses
mock eBay listings, deterministic market statistics, and a replaceable seller
model interface to demonstrate negotiation, approval escalation, and complete
conversation history.

## Run the demo

```bash
python3 -m ebay_negotiation_agent.demo
```

To respond manually as the seller:

```bash
python3 -m ebay_negotiation_agent.demo --seller human
```

In human-seller mode, respond to each buyer offer with `a` to accept, `c` to
counter, or `d` to decline. If your counteroffer exceeds the buyer's ceiling,
the demo exposes the buyer approval step so you can test acceptance, budget
escalation, or rejection.

## Run tests

```bash
python3 -m unittest discover -s ebay_negotiation_agent/tests -v
```

The seller model is intentionally replaceable. `MockSellerModel` and
`InteractiveSellerModel` both implement the `SellerModel` protocol. A
production adapter can call another LLM through that same interface while
preserving the agent, market-analysis, and approval-policy code.
