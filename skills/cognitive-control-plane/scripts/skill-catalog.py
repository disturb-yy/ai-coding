"""Read skill headers only. A host inventory, when supplied, controls availability."""
import argparse
import json
import re
import sys
from pathlib import Path

import yaml


def header(path):
    with path.open(encoding="utf-8-sig") as stream:
        if stream.readline().strip() != "---":
            return {}
        lines = []
        for line in stream:
            if line.strip() == "---":
                return yaml.safe_load("".join(lines)) or {}
            lines.append(line)
    raise ValueError("unterminated header")


def terms(text):
    words = set(re.findall(r"[a-z0-9]+", text.casefold()))
    for run in re.findall(r"[\u4e00-\u9fff]+", text):
        words.update(run[i:i + 2] for i in range(max(1, len(run) - 1)))
    return words


def catalog(roots, available, inputs):
    found, aliases = {}, {}
    for root in roots:
        for path in sorted(root.glob("*/SKILL.md")):
            if ".bak-ccp-" in path.parent.name:
                continue
            try:
                meta = header(path)
                name = meta.get("name")
                if not isinstance(name, str) or not name:
                    continue
                if available is not None and name not in available:
                    qualified = [entry for entry in available if entry.endswith(":" + name)]
                    if len(qualified) != 1:
                        continue
                    name = qualified[0]
                description = meta.get("description", "")
                hints = (meta.get("metadata") or {}).get("cognitive", {})
                match = re.match(r"Compatibility alias for ([\w-]+)", description, re.I)
                if match:
                    aliases[name] = match[1]
                    continue
                if meta.get("disable-model-invocation") or name in found:
                    continue
                required = hints.get("requires", [])
                excluded = hints.get("excludes", [])
                if not all(isinstance(group, list) and all(isinstance(value, str) for value in group)
                           for group in (required, excluded)):
                    continue
                if set(required) - inputs or set(excluded) & inputs:
                    continue
                keywords = []
                for key in ("capabilities", "triggers", "produces"):
                    values = hints.get(key, [])
                    values = values if isinstance(values, list) else [values]
                    keywords.extend(value for value in values if isinstance(value, str))
                for alias in hints.get("aliases", []):
                    aliases[alias] = name
                found[name] = dict(name=name, description=description, hints=keywords,
                                   path=str(path.resolve()))
            except (OSError, ValueError, TypeError, AttributeError, yaml.YAMLError) as error:
                print(f"{path}: {error}", file=sys.stderr)
    return found, aliases


def intent_terms(query):
    intents = {
        "diagnose debug problem": ("排查", "没反应", "异常", "报错", "故障", "失败"),
        "review reviewing": ("审查", "评审", "检查"),
        "frontend ui": ("界面", "页面", "交互", "前端"),
        "design prototype": ("设计", "原型"),
        "exploring project": ("探索", "理解项目", "梳理"),
        "coding implement": ("开发", "实现", "编码"),
        "test testing": ("测试", "验证"),
    }
    return {word for key, hints in intents.items() if any(hint in query for hint in hints)
            for word in key.split()}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("roots", type=Path, nargs="+")
    parser.add_argument("--available", type=Path, help="JSON array of host skill names")
    parser.add_argument("--input", action="append", default=[])
    parser.add_argument("--stage", default="")
    parser.add_argument("--failed", action="append", default=[])
    parser.add_argument("--query", default="")
    parser.add_argument("--limit", type=int, default=8)
    args = parser.parse_args()
    available = set(json.loads(args.available.read_text())) if args.available else None
    found, aliases = catalog(args.roots, available, set(args.input))
    query = aliases.get(args.query, args.query)
    search = terms(query) | intent_terms(query) | terms(args.stage)
    diagnosing = bool(search & {"diagnose", "debug"})
    software_fault = diagnosing and bool(search & {"frontend", "ui", "bug", "bugs", "runtime", "error"})
    matches = []
    for name, skill in found.items():
        title = terms(name)
        description = terms(skill["description"] + " " + " ".join(skill["hints"]))
        score = len(search & title) * 3 + len(search & description) + len(search & terms(" ".join(skill["hints"]))) * 2
        if diagnosing and title & {"diagnosing", "diagnosis", "debugging"}:
            score += 12
        if software_fault and "non-code" in skill["description"].lower():
            score -= 25
        if software_fault and (title | description) & {"bugs", "debugging", "regressions"}:
            score += 8
        if name in args.failed:
            score -= 6
        if name == query:
            score += 100
        if not query or score > 0:
            matches.append(dict(skill, score=score))
    matches.sort(key=lambda item: (-item["score"], item["name"]))
    print(json.dumps(matches[:max(0, args.limit)], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
