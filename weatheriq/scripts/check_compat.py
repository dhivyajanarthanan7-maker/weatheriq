"""Static cross-module compatibility audit. No database or network needed.

    python scripts/check_compat.py [project_root]      (exit code 1 if any problem is found)

Checks (project packages are auto-detected: any top-level folder with __init__.py):
  1. every .py file compiles
  2. `from project.module import name`  -> `name` really exists in that module (or is a submodule)
  3. `alias.attr` where alias is a project module (e.g. `db.connect`)  -> `attr` exists
  4. circular imports among module-level imports
  5. third-party imports are listed in requirements.txt
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

SKIP_DIRS = {".venv", "venv", "__pycache__", ".git", "node_modules", "build", "dist"}
# import name -> requirements.txt name (only where they differ)
PIP_NAMES = {"dotenv": "python-dotenv", "sklearn": "scikit-learn", "yaml": "pyyaml", "PIL": "pillow", "cv2": "opencv-python"}


def py_files(root: Path):
    return [p for p in root.rglob("*.py") if not SKIP_DIRS & set(p.relative_to(root).parts)]


def module_name(root: Path, path: Path) -> str:
    parts = list(path.relative_to(root).with_suffix("").parts)
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def defined_names(tree: ast.AST) -> set[str]:
    names: set[str] = set()
    for node in tree.body:  # top level only (also descend into if/try for conditional definitions)
        stack = [node]
        while stack:
            n = stack.pop()
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(n.name)
            elif isinstance(n, ast.Assign):
                for t in n.targets:
                    names.update(x.id for x in ast.walk(t) if isinstance(x, ast.Name))
            elif isinstance(n, (ast.AnnAssign, ast.AugAssign)) and isinstance(n.target, ast.Name):
                names.add(n.target.id)
            elif isinstance(n, (ast.Import, ast.ImportFrom)):
                for a in n.names:
                    names.add((a.asname or a.name).split(".")[0])
            elif isinstance(n, (ast.If, ast.Try)):
                stack.extend(n.body + n.orelse + getattr(n, "finalbody", []) + [h for hh in getattr(n, "handlers", []) for h in hh.body])
    return names


def main(root: Path) -> int:
    problems: list[str] = []
    files = py_files(root)
    mods = {module_name(root, p): p for p in files}
    packages = {m.split(".")[0] for m in mods if "." in m} | {m for m, p in mods.items() if p.name == "__init__.py"}
    trees: dict[str, ast.AST] = {}
    for m, p in mods.items():
        try:
            trees[m] = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
            compile(p.read_text(encoding="utf-8"), str(p), "exec")
        except SyntaxError as exc:
            problems.append(f"[syntax] {p.relative_to(root)}:{exc.lineno}: {exc.msg}")
    defs = {m: defined_names(t) for m, t in trees.items()}

    graph: dict[str, set[str]] = {m: set() for m in trees}
    third_party: dict[str, str] = {}
    stdlib = sys.stdlib_module_names

    for m, tree in trees.items():
        rel = mods[m].relative_to(root)
        aliases: dict[str, str] = {}
        top_level = set(map(id, tree.body))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                top = node.module.split(".")[0]
                if top in packages:
                    for a in node.names:
                        if node.module in trees:
                            sub = f"{node.module}.{a.name}"
                            if a.name != "*" and a.name not in defs[node.module] and sub not in trees:
                                problems.append(f"[import] {rel}:{node.lineno}: cannot import '{a.name}' from '{node.module}' "
                                                f"(not defined in {mods[node.module].relative_to(root)})")
                            if sub in trees:
                                aliases[a.asname or a.name] = sub
                            if id(node) in top_level:
                                graph[m].add(node.module if sub not in trees else sub)
                        else:
                            problems.append(f"[import] {rel}:{node.lineno}: module '{node.module}' not found in project")
                elif top not in stdlib:
                    third_party.setdefault(top, f"{rel}:{node.lineno}")
            elif isinstance(node, ast.Import):
                for a in node.names:
                    top = a.name.split(".")[0]
                    if top in packages and a.name in trees:
                        aliases[a.asname or a.name] = a.name
                        if id(node) in top_level:
                            graph[m].add(a.name)
                    elif top not in packages and top not in stdlib:
                        third_party.setdefault(top, f"{rel}:{node.lineno}")
        for node in ast.walk(tree):                      # alias.attr where alias is a project module
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in aliases:
                target = aliases[node.value.id]
                sub = f"{target}.{node.attr}"
                if node.attr not in defs[target] and sub not in trees:
                    problems.append(f"[attr] {rel}:{node.lineno}: '{node.value.id}.{node.attr}' but {target} defines no '{node.attr}'")

    # circular imports (module-level edges only)
    state: dict[str, int] = {}
    def dfs(n: str, path: list[str]) -> None:
        state[n] = 1
        for d in graph.get(n, ()):
            if d not in graph:
                continue
            if state.get(d) == 1:
                problems.append("[circular] " + " -> ".join([*path[path.index(d):], n, d] if d in path else [n, d]))
            elif d not in state:
                dfs(d, [*path, n])
        state[n] = 2
    for m in graph:
        if m not in state:
            dfs(m, [])

    req = root / "requirements.txt"
    if req.exists():
        listed = {line.split("[")[0].split("=")[0].split(">")[0].split("<")[0].strip().lower().replace("_", "-")
                  for line in req.read_text().splitlines() if line.strip() and not line.startswith("#")}
        for imp, where in sorted(third_party.items()):
            pip = PIP_NAMES.get(imp, imp).lower().replace("_", "-")
            local = {m.split('.')[-1] for m in trees}      # e.g. scripts/ modules imported via sys.path
            if pip not in listed and imp not in local and not (root / imp).exists():
                problems.append(f"[deps] '{imp}' imported at {where} but '{pip}' is not in requirements.txt")
    else:
        problems.append("[deps] requirements.txt not found")

    print(f"Checked {len(trees)} modules ({', '.join(sorted(packages))}); {len(third_party)} third-party imports.")
    for p in problems:
        print(" ", p)
    print("OK: no compatibility problems found." if not problems else f"FAILED: {len(problems)} problem(s).")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()))
