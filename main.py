"""Cloud Function (2nd gen) entry point.

Triggered by a Pub/Sub message published by a Cloud Monitoring notification
channel. The message body is the alert JSON; we hand it to the Gemini agent
to inspect and remediate.
"""

from __future__ import annotations

import base64
import json
import logging
import os
from typing import Any

import functions_framework
from cloudevents.http import CloudEvent

from agent import remediate

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
log = logging.getLogger("devops-agent")


def _decode_pubsub(event: CloudEvent) -> dict[str, Any]:
    message = event.data.get("message", {}) if event.data else {}
    raw = message.get("data")
    if not raw:
        return {}
    try:
        decoded = base64.b64decode(raw).decode("utf-8")
    except Exception:
        log.exception("Failed to base64-decode Pub/Sub data")
        return {"raw": raw}
    try:
        return json.loads(decoded)
    except json.JSONDecodeError:
        return {"text": decoded}


@functions_framework.cloud_event
def on_uptime_alert(event: CloudEvent) -> None:
    payload = _decode_pubsub(event)
    log.info("Received alert payload (keys=%s)", list(payload.keys()))

    result = remediate(payload)
    log.info(
        "Agent summary: %s | actions=%d turns=%d",
        result["summary"],
        len(result["actions"]),
        result["turns"],
    )
    for action in result["actions"]:
        log.info("action %s args=%s result=%s",
                 action["tool"], action["args"], action["result"])
