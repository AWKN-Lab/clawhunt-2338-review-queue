"""Route inventory check for S5-IP-026 (ClawHunt #2338 sample).

Acceptance criterion 3: the module must contain no interface that sends
an AI output externally without review. This script inventories every
top-level function in src/ and every outbound HTTP call, and fails when:

- a function name carries a direct-send verb (send / publish / deliver /
  notify / broadcast / post_to / share_to) that is not the single
  allowlisted export entry point, or
- the allowlisted export entry point (export_publish_draft) does not
  contain the approved + guest_confirmed guard, or
- any src file makes an outbound HTTP call (requests / httpx / urllib).

Run: python3 scripts/check_routes.py [src-dir]
Exit 0 only when the inventory is clean. Prints the inventory either way.
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

DIRECT_SEND_VERBS = ("send", "publish", "deliver", "notify", "broadcast",
                     "post_to", "share_to")
# The one export entry point, allowed only because it enforces the guard.
ALLOWLISTED_EXPORT = "export_publish_draft"
HTTP_MODULES = ("requests", "httpx", "urllib")


def inventory(src_dir: Path) -> tuple[list[str], list[str]]:
    """Return (functions, problems) for all .py files under src_dir."""
    functions: list[str] = []
    problems: list[str] = []
    for path in sorted(src_dir.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        source = path.read_text(encoding="utf-8")
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                functions.append("%s:%s" % (path.relative_to(src_dir.parent), node.name))
                if node.name == ALLOWLISTED_EXPORT:
                    body = ast.get_source_segment(source, node) or ""
                    if "approved" not in body or "guest_confirmed" not in body:
                        problems.append(
                            "%s: %s is missing the approved+guest_confirmed guard"
                            % (path.name, node.name)
                        )
                elif any(v in node.name for v in DIRECT_SEND_VERBS):
                    problems.append(
                        "%s: %s looks like a direct-send interface"
                        % (path.name, node.name)
                    )
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = []
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif node.module:
                    names = [node.module]
                for name in names:
                    if any(name == m or name.startswith(m + ".") for m in HTTP_MODULES):
                        problems.append(
                            "%s: outbound HTTP import %s" % (path.name, name)
                        )
    return functions, problems


def main(argv: list[str]) -> int:
    src_dir = Path(argv[1]) if len(argv) > 1 else Path(__file__).resolve().parents[1] / "src"
    functions, problems = inventory(src_dir)
    print("ROUTE INVENTORY: %d functions" % len(functions))
    for fn in functions:
        print("  - %s" % fn)
    if problems:
        print("ROUTE CHECK: FAIL (%d problem(s))" % len(problems))
        for problem in problems:
            print("  ! %s" % problem)
        return 1
    print("ROUTE CHECK: PASS (no direct-send interface without review)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
