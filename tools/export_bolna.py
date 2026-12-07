"""Read-only export of the saved Kairo agent through Bolna's official MCP API."""

import argparse
import copy
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "kairo-screening"))
from settings import load_local_keys

DEFAULT_AGENT = "23ff7661-76bd-4a7c-9da5-e96958a00f3e"
MCP_URL = "https://mcp.bolna.ai/api/mcp"
SECRET_FIELDS = {"api_key", "authorization", "access_token", "refresh_token", "secret",
                 "password", "webhook_headers", "sip_headers", "whitelist_phone_numbers",
                 "apikey", "api-key", "token", "client_secret", "secret_key",
                 "x-api-key", "x-goog-api-key", "headers"}


def read_tool(name, agent_id, key):
    request = Request(MCP_URL, method="POST", headers={
        "Authorization": f"Bearer {key}", "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }, data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
        "name": name, "arguments": {"agent_id": agent_id},
    }}).encode())
    try:
        with urlopen(request, timeout=60) as response:
            raw = response.read().decode()
        messages = [json.loads(raw)] if raw.lstrip().startswith("{") else [
            json.loads(line[5:].strip()) for line in raw.splitlines() if line.startswith("data:")]
        message = next(item for item in messages if item.get("id") == 1)
        result = message["result"]
        if result.get("isError"):
            raise ValueError("Bolna rejected the read")
        if result.get("structuredContent") is not None:
            return result["structuredContent"]
        return json.loads(next(item["text"] for item in result["content"] if item["type"] == "text"))
    except HTTPError as error:
        raise RuntimeError(f"Bolna export returned HTTP {error.code}; check access to this agent.") from None
    except (URLError, TimeoutError, ValueError, KeyError, StopIteration):
        raise RuntimeError("Could not read a complete saved Bolna configuration. No agent was changed.") from None


def sanitize(value, path="", removed=None):
    removed = removed if removed is not None else []
    if isinstance(value, dict):
        output = {}
        for name, item in value.items():
            item_path = f"{path}.{name}" if path else name
            if name.lower() in SECRET_FIELDS and item:
                removed.append(item_path)
                output[name] = None
            elif name == "context_data":
                if item:
                    removed.append(item_path)
                output[name] = {}
            else:
                output[name] = sanitize(item, item_path, removed)
        return output
    if isinstance(value, list):
        return [sanitize(item, f"{path}[{index}]", removed) for index, item in enumerate(value)]
    return value


def write_snapshot(graph_result, agent_result, destination):
    validation = graph_result["validation"]
    if not validation.get("valid") or validation.get("errors"):
        raise ValueError("The saved graph failed Bolna validation. Resolve errors before exporting.")
    removed = []
    graph = sanitize(copy.deepcopy(graph_result["graph"]), "graph", removed)
    agent = sanitize({name: copy.deepcopy(agent_result[name]) for name in
                      ("agent_name", "agent_type", "agent_welcome_message", "tasks", "agent_prompts")
                      if name in agent_result}, "agent", removed)
    # Keep both snapshots tied to the same canonical graph.
    agent["tasks"][graph_result["task_index"]]["tools_config"]["llm_agent"]["llm_config"] = graph
    payloads = {"kairo.graph.json": graph, "kairo.agent.json": agent,
                "validation.json": validation}
    encoded = {name: (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode()
               for name, data in payloads.items()}
    key = os.environ.get("BOLNA_API_KEY", "")
    for name, content in encoded.items():
        if (key and key.encode() in content) or re.search(rb"bn-[0-9a-f]{32}|AIza[\w-]{30,}", content):
            raise ValueError(f"A credential was found in {name}; refusing to write the export.")
    manifest = {
        "format": "Bolna saved API graph snapshot (not the graph editor's native download wrapper)",
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "source_agent_id": graph_result["agent_id"], "agent_name": graph_result["agent_name"],
        "task_index": graph_result["task_index"], "start_node": graph["current_node_id"],
        "node_count": len(graph["nodes"]),
        "edge_count": sum(len(node.get("edges") or []) for node in graph["nodes"]),
        "removed_private_fields": removed,
        "sha256": {name: hashlib.sha256(content).hexdigest() for name, content in encoded.items()},
    }
    destination.mkdir(parents=True, exist_ok=True)
    for name, content in encoded.items():
        (destination / name).write_bytes(content)
    (destination / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent-id", default=DEFAULT_AGENT)
    parser.add_argument("--out", type=Path, default=ROOT / "bolna")
    args = parser.parse_args()
    load_local_keys()
    key = os.environ.get("BOLNA_API_KEY", "").strip()
    if not key:
        parser.error("Set BOLNA_API_KEY in the environment or repository .env file.")
    try:
        manifest = write_snapshot(read_tool("get_graph_agent", args.agent_id, key),
                                  read_tool("get_agent", args.agent_id, key), args.out)
        print(f"Exported {manifest['node_count']} nodes and {manifest['edge_count']} transitions to {args.out}.")
        print("Read-only export: no live agent was modified and no calls were placed.")
    except (RuntimeError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"Export failed: {error}\n")


if __name__ == "__main__":
    main()
