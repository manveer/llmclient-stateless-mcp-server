"""Compare two complete MCP tool lists offline. Exit 0 = match, 1 = review, 2 = invalid input."""
import argparse
import json
import sys
from pathlib import Path


def unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON key")
    return obj


def read(path):
    data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_keys)
    if not isinstance(data, dict) or not isinstance(data.get("tools"), list):
        raise ValueError("expected an object with a tools array")
    if data.get("nextCursor") is not None:
        raise ValueError("incomplete list: collect all pages first")
    tools = {}
    for tool in data["tools"]:
        name = tool.get("name") if isinstance(tool, dict) else None
        if not isinstance(name, str) or not name or name in tools:
            raise ValueError("missing or duplicate tool name")
        if not isinstance(tool.get("inputSchema"), dict):
            raise ValueError("missing input schema")
        tools[name] = tool
    return tools


def changes(old, new):
    for name in sorted(old.keys() | new.keys()):
        label = ascii(name)
        if name not in old:
            yield f"added {label}"
        elif name not in new:
            yield f"removed {label}"
        else:
            a, b = old[name], new[name]
            for key in sorted(a.keys() | b.keys()):
                if (key not in a or key not in b or
                        json.dumps(a[key], sort_keys=True, allow_nan=False) !=
                        json.dumps(b[key], sort_keys=True, allow_nan=False)):
                    yield f"changed {label} field {ascii(key)}"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("approved", type=Path)
    parser.add_argument("observed", type=Path)
    args = parser.parse_args()
    try:
        result = list(changes(read(args.approved), read(args.observed)))
    except (OSError, ValueError, RecursionError) as error:
        parser.error(str(error))
    print("\n".join(result) if result else "match")
    sys.exit(1 if result else 0)
