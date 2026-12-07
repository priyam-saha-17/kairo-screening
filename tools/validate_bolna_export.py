"""Validate the committed graph and its checksums offline; never calls Bolna."""

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "bolna"


def main():
    manifest = json.loads((ROOT / "manifest.json").read_text())
    for name, expected in manifest["sha256"].items():
        assert Path(name).name == name, "Manifest filenames must stay inside bolna/"
        assert hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == expected, f"Checksum mismatch: {name}"
    graph = json.loads((ROOT / "kairo.graph.json").read_text())
    agent = json.loads((ROOT / "kairo.agent.json").read_text())
    validation = json.loads((ROOT / "validation.json").read_text())
    ids = [node["id"] for node in graph["nodes"]]
    assert len(ids) == len(set(ids)), "Duplicate node IDs"
    assert graph["current_node_id"] in ids, "Missing start node"
    edges = [(node["id"], edge["to_node_id"]) for node in graph["nodes"] for edge in node.get("edges") or []]
    assert all(target in ids for _, target in edges), "Unknown transition target"
    reached = {graph["current_node_id"]}
    while True:
        expanded = reached | {target for source, target in edges if source in reached}
        if expanded == reached:
            break
        reached = expanded
    assert reached == set(ids), "Unreachable nodes"
    assert len(ids) == manifest["node_count"] and len(edges) == manifest["edge_count"]
    assert agent["tasks"][manifest["task_index"]]["tools_config"]["llm_agent"]["llm_config"] == graph
    assert validation["valid"] and not validation["errors"], "Saved Bolna validation failed"
    print(f"Export verified: {len(ids)} reachable nodes, {len(edges)} valid transitions, matching agent snapshot and checksums.")


if __name__ == "__main__":
    main()
