"""Route inventory check for S5-IP-026 (ClawHunt #2338 sample).

Acceptance criterion 3: the module must contain no interface that sends
an AI output externally without review. This script inventories every
top-level function in src/ (sync and async) and every outbound HTTP call,
and fails when:

- a function name carries a direct-send verb (send / publish / deliver /
  notify / broadcast / post_to / share_to) that is not the single
  allowlisted export entry point, or
- a function body calls a direct-send callee (for example an async
  function that awaits send_external), or
- the allowlisted export entry point (export_publish_draft) does not
  contain an actually enforced approved + guest_confirmed guard, or
- any src file makes an outbound HTTP call (requests / httpx / urllib).

Guard keywords alone prove nothing (M3 fix, 2026-11-28 rework): a guard
counts as enforced only when an `if` whose test mentions approved or
guest_confirmed raises inside its body. A function that merely mentions
the keywords in a comment, a string, or an assignment -- or that checks
them and then sends anyway -- is flagged. Async functions are inventoried
exactly like sync ones.

The two guards are verified separately (M13 fix, 2026-11-28 rework
round 2): the approved guard and the guest_confirmed guard each need
their own enforced conditional raise. A function that enforces only
one of them is flagged, naming the missing guard; the old OR check
(one keyword plus any raise counted as both) is gone.

Disclosure: the sample callback is a pure-function simulation; there is
no real HTTP route in this repository. Production mounts
handle_review_callback at POST /api/ip/review-callbacks.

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


# The two export guards, verified separately (M13): the approved guard
# (only review_status == approved may be exported) and the
# guest_confirmed guard (only a guest-confirmed output may be exported).
GUARD_KEYWORDS = ("approved", "guest_confirmed")


def _missing_guards(func_node: ast.AST, source: str) -> list[str]:
    """Guard keywords with no enforced conditional raise of their own.

    Each guard counts as enforced only when an `if` whose test mentions
    that guard's keyword raises inside its body. Returns the list of
    guard keywords that are missing enforcement (empty when both hold).
    """
    missing: list[str] = []
    for keyword in GUARD_KEYWORDS:
        enforced = False
        for node in ast.walk(func_node):
            if isinstance(node, ast.If):
                test_src = ast.get_source_segment(source, node.test) or ""
                if keyword in test_src:
                    if any(isinstance(n, ast.Raise) for n in ast.walk(node)):
                        enforced = True
                        break
        if not enforced:
            missing.append(keyword)
    return missing


def _guard_is_enforced(func_node: ast.AST, source: str) -> bool:
    """True only if both guards are enforced, each on its own.

    The test expression must mention the guard and the if body must
    contain a raise: keywords in a comment, a string literal, or a plain
    assignment do not count, and neither does a check that never raises.
    One enforced guard never stands in for the other (M13): a function
    enforcing only approved, or only guest_confirmed, returns False.
    """
    return not _missing_guards(func_node, source)


def _direct_send_calls(func_node: ast.AST) -> list[str]:
    """Callee names in the body that carry a direct-send verb."""
    found: list[str] = []
    for node in ast.walk(func_node):
        if isinstance(node, ast.Call):
            func = node.func
            name = ""
            if isinstance(func, ast.Name):
                name = func.id
            elif isinstance(func, ast.Attribute):
                name = func.attr
            if name and any(v in name for v in DIRECT_SEND_VERBS):
                found.append(name)
    return found


def inventory(src_dir: Path) -> tuple[list[str], list[str]]:
    """Return (functions, problems) for all .py files under src_dir."""
    functions: list[str] = []
    problems: list[str] = []
    for path in sorted(src_dir.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        source = path.read_text(encoding="utf-8")
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                kind = "async " if isinstance(node, ast.AsyncFunctionDef) else ""
                functions.append("%s:%s%s" % (path.relative_to(src_dir.parent), kind, node.name))
                if node.name == ALLOWLISTED_EXPORT:
                    body = ast.get_source_segment(source, node) or ""
                    missing = _missing_guards(node, source)
                    if missing and "approved" not in body \
                            and "guest_confirmed" not in body:
                        problems.append(
                            "%s: %s is missing the approved+guest_confirmed guard"
                            % (path.name, node.name)
                        )
                    elif missing:
                        problems.append(
                            "%s: %s mentions the guard keywords but never "
                            "enforces them (missing enforced guard(s): %s)"
                            % (path.name, node.name, ", ".join(missing))
                        )
                    for callee in _direct_send_calls(node):
                        problems.append(
                            "%s: %s bypasses the guard via direct-send call %s"
                            % (path.name, node.name, callee)
                        )
                else:
                    if any(v in node.name for v in DIRECT_SEND_VERBS):
                        problems.append(
                            "%s: %s looks like a direct-send interface"
                            % (path.name, node.name)
                        )
                    for callee in _direct_send_calls(node):
                        problems.append(
                            "%s: %s bypasses review via direct-send call %s"
                            % (path.name, node.name, callee)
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
