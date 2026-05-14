"""Gemini-driven agent that reasons about a VM uptime alert and runs GCP tools.

The agent receives the alert payload, decides which VM is affected, checks
its status, starts it if down, then audits firewall rules on its target tags
and re-enables any that are disabled.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

from google import genai
from google.genai import types

from gcp_tools import TOOL_REGISTRY

log = logging.getLogger(__name__)

GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
GCP_PROJECT_ID = os.environ["GCP_PROJECT_ID"]
GCP_LOCATION = os.environ.get("GCP_LOCATION", "us-central1")
MAX_AGENT_TURNS = int(os.environ.get("MAX_AGENT_TURNS", "10"))

SYSTEM_INSTRUCTION = """You are a Google Cloud DevOps remediation agent.

You receive a Cloud Monitoring uptime alert payload. Your job:

1. Identify the affected VM (instance name + zone if present in the payload).
2. Call `find_instance` or `get_instance_status` to confirm its current state.
3. If the VM status is TERMINATED, STOPPING, or STOPPED, call `start_instance`.
   If it is already RUNNING, do not start it.
4. Audit firewall rules that target the VM's network tags by calling
   `list_firewall_rules`. For any rule where `disabled` is true, call
   `enable_firewall_rule` to re-enable it.
5. When all required actions are done, reply with a short final summary
   (no further tool calls) describing what you observed and what you changed.

Rules:
- Only operate on the VM identified in the alert. Never start unrelated VMs.
- Never disable a firewall rule — you only re-enable disabled ones.
- If the alert payload is ambiguous or the VM cannot be found, say so plainly
  and stop. Do not guess instance names.
"""

FUNCTION_DECLARATIONS = [
    {
        "name": "find_instance",
        "description": "Locate a VM by name across all zones in the project.",
        "parameters": {
            "type": "object",
            "properties": {"instance_name": {"type": "string"}},
            "required": ["instance_name"],
        },
    },
    {
        "name": "get_instance_status",
        "description": "Get current status and network tags of a VM in a known zone.",
        "parameters": {
            "type": "object",
            "properties": {
                "instance_name": {"type": "string"},
                "zone": {"type": "string"},
            },
            "required": ["instance_name", "zone"],
        },
    },
    {
        "name": "start_instance",
        "description": "Start a stopped VM. Use only when status is not RUNNING.",
        "parameters": {
            "type": "object",
            "properties": {
                "instance_name": {"type": "string"},
                "zone": {"type": "string"},
            },
            "required": ["instance_name", "zone"],
        },
    },
    {
        "name": "list_firewall_rules",
        "description": (
            "List firewall rules in the project. If network_tag is given, only "
            "return rules whose target tags include it."
        ),
        "parameters": {
            "type": "object",
            "properties": {"network_tag": {"type": "string"}},
        },
    },
    {
        "name": "enable_firewall_rule",
        "description": "Re-enable a disabled firewall rule by name.",
        "parameters": {
            "type": "object",
            "properties": {"rule_name": {"type": "string"}},
            "required": ["rule_name"],
        },
    },
]


def _build_client() -> genai.Client:
    return genai.Client(vertexai=True, project=GCP_PROJECT_ID, location=GCP_LOCATION)


def _dispatch(name: str, args: dict[str, Any]) -> dict[str, Any]:
    fn = TOOL_REGISTRY.get(name)
    if fn is None:
        return {"error": f"unknown tool: {name}"}
    try:
        return fn(**args)
    except Exception as exc:  # surface to model so it can recover
        log.exception("Tool %s failed", name)
        return {"error": f"{type(exc).__name__}: {exc}"}


def remediate(alert_payload: dict[str, Any]) -> dict[str, Any]:
    """Run the agent loop. Returns a summary of actions taken."""
    client = _build_client()
    tools = [types.Tool(function_declarations=FUNCTION_DECLARATIONS)]
    config = types.GenerateContentConfig(
        system_instruction=SYSTEM_INSTRUCTION,
        tools=tools,
        temperature=0.1,
    )

    contents: list[types.Content] = [
        types.Content(
            role="user",
            parts=[types.Part.from_text(
                text="Cloud Monitoring uptime alert payload:\n"
                     + json.dumps(alert_payload, indent=2)
            )],
        )
    ]

    actions: list[dict[str, Any]] = []

    for turn in range(MAX_AGENT_TURNS):
        response = client.models.generate_content(
            model=GEMINI_MODEL, contents=contents, config=config
        )
        candidate = response.candidates[0]
        parts = candidate.content.parts or []
        function_calls = [p.function_call for p in parts if p.function_call]

        if not function_calls:
            summary = "".join(p.text for p in parts if getattr(p, "text", None))
            log.info("Agent finished after %d turn(s)", turn + 1)
            return {"summary": summary, "actions": actions, "turns": turn + 1}

        contents.append(candidate.content)
        tool_response_parts: list[types.Part] = []
        for call in function_calls:
            args = dict(call.args or {})
            log.info("Agent calling %s(%s)", call.name, args)
            result = _dispatch(call.name, args)
            actions.append({"tool": call.name, "args": args, "result": result})
            tool_response_parts.append(
                types.Part.from_function_response(name=call.name, response=result)
            )
        contents.append(types.Content(role="user", parts=tool_response_parts))

    log.warning("Agent exceeded MAX_AGENT_TURNS=%d", MAX_AGENT_TURNS)
    return {
        "summary": "Agent stopped: exceeded max turns.",
        "actions": actions,
        "turns": MAX_AGENT_TURNS,
    }
