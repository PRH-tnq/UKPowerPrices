"""Claude API prices for the cost estimates in the log (USD per million tokens: input, output).

From Anthropic's pricing page, checked 8 Dec 2026 (https://platform.claude.com/docs/en/about-claude/pricing).
Haiku 5.5's price is for prompts up to 100,000 tokens, which covers every UKPP request. Matched by the longest
model-name prefix; an unknown model is costed at the Sonnet 5.5 price.
"""
from __future__ import annotations

PRICES = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-opus-5-5": (4.0, 20.0),
    "claude-sonnet-5": (2.0, 10.0),
    "claude-opus-5": (5.0, 25.0),
    "claude-haiku-4-5": (1.0, 5.0),
    "claude-sonnet-4": (3.0, 15.0),
    "claude-opus-4-1": (15.0, 75.0),
    "claude-opus-4": (5.0, 25.0),
}
DEFAULT = (2.0, 10.0)


def price(model: str) -> tuple[float, float]:
    best = max((k for k in PRICES if str(model).startswith(k)), key=len, default=None)
    return PRICES[best] if best else DEFAULT


def cost(model: str, usage: dict) -> float:
    """USD for a usage dict with "in" and "out" token counts."""
    p_in, p_out = price(model)
    return (usage.get("in", 0) * p_in + usage.get("out", 0) * p_out) / 1e6
