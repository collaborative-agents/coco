"""OpenAI-compatible JSON completion used by the agent and evaluator."""

import sys
import time

import httpx


def complete(endpoint, model, key, messages, *, max_completion_tokens=1500):
    for attempt in range(9):
        try:
            r = httpx.post(
                endpoint.rstrip("/") + "/chat/completions",
                headers={"Authorization": "Bearer " + key} if key else {},
                timeout=180,
                json={
                    "model": model,
                    "messages": messages,
                    "max_completion_tokens": max_completion_tokens,
                    "response_format": {"type": "json_object"},
                },
            )
            if r.status_code < 400:
                body = r.json()
                return body["choices"][0]["message"]["content"] or "", body["usage"]
            if r.status_code not in (408, 429, 500, 502, 503, 504):
                raise RuntimeError(f"{r.status_code}: {r.text[:350]}")
            print("Retryable status", r.status_code, file=sys.stderr)
        except httpx.TransportError as e:
            print("Transport retry", type(e).__name__, file=sys.stderr)
        time.sleep(min(60, 2**attempt))
    raise RuntimeError("Inference retry limit exceeded")
