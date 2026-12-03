"""A fake Decisions endpoint for offline replay. Its answers are a toy rule, not a model."""

import json

from tradebot.clock import SimulatedClock


class FakeModelTransport:
    def __init__(self, clock: SimulatedClock, latency_ms: float = 200):
        self._clock = clock
        self._latency_ms = latency_ms

    def post(self, headers, body, timeout_s):
        self._clock.advance(self._latency_ms)
        request = json.loads(body)
        state = request["state"]
        if "direction" in request["questions"]:
            up = min(0.9, max(0.05, 0.34 + state["features"]["return_5m"] * 100))
            probabilities = {"up": up, "down": (1 - up) / 2, "flat": (1 - up) / 2}
            choice = max(probabilities, key=probabilities.get)
            answers = {
                "direction": {"type": "choice", "choice": choice, "probabilities": probabilities}
            }
        else:
            headline = state["third_party_text"]["headline"].lower()
            if "refuse" in headline:
                answers = {"material": {"type": "refusal"}, "tone": {"type": "refusal"}}
            else:
                tone = "positive" if "raises" in headline else "neutral"
                probabilities = {t: float(t == tone) for t in ("positive", "negative", "neutral")}
                answers = {
                    "material": {"type": "noul", "noul": 0.9},
                    "tone": {"type": "choice", "choice": tone, "probabilities": probabilities},
                }
        reply = {
            "model": request["model"],
            "provider": "FakeProvider",
            "answers": answers,
            "usage": {"input_tokens": 0, "output_tokens": 0, "cost": 0},
        }
        return 200, json.dumps(reply).encode()
