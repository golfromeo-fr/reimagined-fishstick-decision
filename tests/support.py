"""Local mock of the System One endpoint for offline tests.

Serves one canned JSON response (any status code) and records every request
(path, Authorization header, parsed body) so tests can assert what was sent —
including that no real API key ever left the machine.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# Canned ticket-routing response, matching decision.py's DEMO questions.
TICKET_RESPONSE = {
    "model": "decision-model",
    "request_id": "7b986c65-b223-9341-b5f0-b988e27ecaac",
    "answers": {
        "department": {
            "type": "choice", "choice": "billing", "confidence": 0.88,
            "probabilities": {"billing": 0.94, "technical": 0.05, "other": 0.01},
        },
        "escalate": {"type": "noul", "noul": 0.99},
        "severity": {
            "type": "score", "score": 2.25, "confidence": 0.91,
            "legend": {
                "0": "Minor issue, no impact on functionality",
                "1": "Some functionality affected, but a workaround exists",
                "2": "Core functionality unavailable, no workaround",
                "3": "Severe business or security impact",
            },
            "probabilities": {"0": 0.0, "1": 0.01, "2": 0.73, "3": 0.26},
        },
    },
    "usage": {"input_tokens": 125},
    "latency_ms": 52.9,
}

# Canned response matching scenarios/listing_questions.json.
SCENARIO_RESPONSE = {
    "model": "decision-model",
    "request_id": "11111111-2222-3333-4444-555555555555",
    "answers": {
        "category": {
            "type": "choice", "choice": "home", "confidence": 0.93,
            "probabilities": {"home": 0.93, "other": 0.07},
        },
        "prohibited": {"type": "noul", "noul": 0.002},
        "spam": {
            "type": "score", "score": 0.13, "confidence": 0.9,
            "legend": {
                "0": "Looks like a normal listing",
                "1": "Slightly unusual, but plausible",
                "2": "Strong scam signals",
                "3": "Unmistakable scam or spam",
            },
            "probabilities": {"0": 0.9, "1": 0.07, "2": 0.02, "3": 0.01},
        },
        "human_review": {"type": "noul", "noul": 0.02},
    },
    "usage": {"input_tokens": 123},
    "latency_ms": 12.5,
}

# Canned response matching scenarios/delivery_claim.py QUESTIONS.
CLAIM_RESPONSE = {
    "model": "decision-model",
    "request_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
    "answers": {
        "order_status": {
            "type": "choice", "choice": "completed", "confidence": 0.95,
            "probabilities": {"completed": 0.95, "pending_delivery": 0.04, "other": 0.01},
        },
        "signed": {"type": "noul", "noul": 0.97},
        "payout_risk": {
            "type": "score", "score": 0.20, "confidence": 0.85,
            "legend": {
                "0": "Evidence consistent, payout can be released",
                "1": "Mostly consistent, spot-check advisable",
                "2": "Insufficient evidence, manual review needed",
                "3": "Evidence contradicts the claim, do not pay out",
            },
            "probabilities": {"0": 0.8, "1": 0.12, "2": 0.05, "3": 0.03},
        },
    },
    "usage": {"input_tokens": 2990},
    "latency_ms": 300.0,
}

# Error payload copied from the API reference's ASSET_UNREFERENCED example.
ERROR_RESPONSE = {
    "code": "InvalidParameter",
    "error_code": "ASSET_UNREFERENCED",
    "message": "<400> InternalError.Algo.InvalidParameter: [ASSET_UNREFERENCED] Asset tracking_page has no matching full-string reference.",
    "details": {"stage": "references", "asset_id": "tracking_page", "field": "/assets/tracking_page"},
    "request_id": "0cd8d01b-a8c2-4ceb-9f11-f8dbc6a31d6b",
}


class MockDecisionServer:
    """Context manager serving one canned response on an ephemeral local port."""

    def __init__(self, response, status=200):
        outer = self
        self.requests = []
        self.status = status
        self.response = response

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0))
                raw = self.rfile.read(length) if length else b""
                entry = {"path": self.path, "auth": self.headers.get("Authorization")}
                try:
                    entry["body"] = json.loads(raw) if raw else None
                except json.JSONDecodeError:
                    entry["body"] = None
                outer.requests.append(entry)
                payload = json.dumps(outer.response).encode("utf-8")
                self.send_response(outer.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def url(self):
        host, port = self._server.server_address
        return f"http://{host}:{port}/systemone"

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._server.shutdown()
        self._server.server_close()
        return False
