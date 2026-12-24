"""Re-evaluate an Agent feature delta using the original selector. JSON in/out."""
import argparse
import json
import sys

from select_components import FEATURES, render_markdown, select_components

IDS = {item["id"] for item in FEATURES}


def validate(items):
    if not isinstance(items, dict):
        raise ValueError("特征集须为 JSON 对象")
    for key, entry in items.items():
        if key not in IDS or not isinstance(entry, dict):
            raise ValueError(f"无效的特征或格式：{key}")
        if entry.get("value") not in ("yes", "no", "later", "unknown"):
            raise ValueError(f"{key} 缺少有效判断")
        evidence = entry.get("evidence")
        if not isinstance(evidence, str) or not evidence.strip():
            raise ValueError(f"{key} 缺少判断依据")


def reselect(data):
    if not isinstance(data, dict) or set(data) != {"before", "changes"}:
        raise ValueError("需要且只接受 before 和 changes")
    before, changes = data["before"], data["changes"]
    validate(before)
    validate(changes)
    merged = {**before, **changes}
    old = {row["id"]: row["decision"] for row in select_components(before)}
    new = select_components(merged)
    return {
        "missing_baseline": sorted(IDS - before.keys()),
        "features": merged,
        "changed_features": [k for k, v in changes.items() if before.get(k) != v],
        "decision_changes": [
            {"id": d["id"], "from": old[d["id"]], "to": d["decision"], "reason": d["reason"]}
            for d in new if old[d["id"]] != d["decision"]
        ],
        "table": render_markdown(new),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=argparse.FileType("r", encoding="utf-8"))
    try:
        print(json.dumps(reselect(json.load(parser.parse_args().input)), ensure_ascii=False, indent=2))
    except ValueError as exc:
        parser.error(str(exc))
