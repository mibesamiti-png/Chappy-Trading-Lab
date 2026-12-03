"""Deterministic offline module overlay for the existing six-file Lab desktop bundle."""

import ast


def bundled_offline_sources(root):
    path = "operations/runner_synthetic_offline_cycles.py"
    original = (root / path).read_text(encoding='utf-8')
    legacy = (root / 'operations/runner_synthetic_cycles.py').read_text(encoding='utf-8')
    tree = ast.parse(original)
    [candidate] = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                   and node.name == "_candidate_engine"]
    [patches] = [node.value for node in candidate.body if isinstance(node, ast.Assign)
                 and any(isinstance(t, ast.Name) and t.id == "patches" for t in node.targets)]
    names = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            key = node.targets[0].id
            if key in ("SCOPE", "SESSION", "REVOKED"):
                names[key] = ast.literal_eval(node.value)
    class Constants(ast.NodeTransformer):
        def visit_Name(self, node):
            if node.id not in names:
                raise ValueError("INSTALLED_LAB_UNKNOWN_BUILD_CONSTANT")
            return ast.copy_location(ast.Constant(names[node.id]), node)
    for old, new, *expected in ast.literal_eval(Constants().visit(patches)):
        if legacy.count(old) != (expected[0] if expected else 1):
            raise ValueError("INSTALLED_LAB_ENGINE_BUILD_ANCHOR")
        legacy = legacy.replace(old, new)
    legacy += ("\nfrom runner_synthetic_offline_cycles import "
               "_decision_entry, _decision_shape, _limit\n")
    lines = original.splitlines(keepends=True)
    start = candidate.decorator_list[0].lineno - 1
    original = "".join(lines[:start]) + (
        "def _candidate_engine():\n"
        "    from runner_offline_review_engine import create_session, revoke, tick\n"
        "    return dict(create_session=create_session, revoke=revoke, tick=tick)\n"
    ) + "".join(lines[candidate.end_lineno:])
    compile(original, "<installed-offline-adapter>", "exec")
    compile(legacy, "<installed-offline-engine>", "exec")
    return dict(runner_synthetic_offline_cycles=original, runner_offline_review_engine=legacy,
                runner_offline_installed=(root / "operations/runner_offline_installed.py").read_text(encoding="utf-8"))

