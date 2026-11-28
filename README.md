# eBay Negotiation Agent

A dependency-free prototype of a market-research-driven buyer agent. It uses
mock eBay listings, deterministic market statistics, and a replaceable seller
model interface to demonstrate negotiation, approval escalation, and complete
conversation history.

## Run the demo

```bash
python3 -m ebay_negotiation_agent.demo
```

## Run tests

```bash
python3 -m unittest discover -s ebay_negotiation_agent/tests -v
```

The seller model is intentionally mocked. A production adapter can implement
the `SellerModel` protocol and call another LLM while preserving the same
agent, market-analysis, and approval-policy interfaces.
