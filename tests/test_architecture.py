"""Architecture rules enforced by static analysis.

Uses `ast` rather than `importlib` — nothing is executed, so a missing optional
dependency cannot make a check silently pass, and no LLM call is made.

The nine rules here are mutation-tested: breaking each one on purpose makes the
corresponding test fail. A rule that cannot fail is decoration.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "interview_bruder"
PAGES = ROOT / "pages"
PROMPTS = SRC / "prompts"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _py_files(directory: Path) -> list[Path]:
    return [p for p in directory.rglob("*.py") if "__pycache__" not in p.parts]


def _parse(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"))


def _all_imports(tree: ast.Module) -> list[tuple[str, list[str]]]:
    """(module, [imported names]) for every import statement in the tree."""
    result = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                result.append((alias.name, []))
        elif isinstance(node, ast.ImportFrom):
            result.append((node.module or "", [a.name for a in node.names]))
    return result


# ---------------------------------------------------------------------------
# Rule 1: streamlit only in ui/
# ---------------------------------------------------------------------------


def test_streamlit_confined_to_ui():
    """Nothing under src/ imports streamlit except the ui/ package."""
    ui_path = SRC / "ui"
    violations = []
    for path in _py_files(SRC):
        if path.is_relative_to(ui_path):
            continue
        for module, _ in _all_imports(_parse(path)):
            if module == "streamlit" or module.startswith("streamlit."):
                violations.append(str(path.relative_to(ROOT)))
                break
    assert not violations, "streamlit imported outside src/ui/:\n" + "\n".join(violations)


# ---------------------------------------------------------------------------
# Rule 2: openai only in llm/
# ---------------------------------------------------------------------------


def test_openai_confined_to_llm():
    """Nothing under src/ imports openai except the llm/ package."""
    llm_path = SRC / "llm"
    violations = []
    for path in _py_files(SRC):
        if path.is_relative_to(llm_path):
            continue
        for module, _ in _all_imports(_parse(path)):
            if module == "openai" or module.startswith("openai."):
                violations.append(str(path.relative_to(ROOT)))
                break
    assert not violations, "openai imported outside src/llm/:\n" + "\n".join(violations)


# ---------------------------------------------------------------------------
# Rule 3: pages define no functions or classes
# ---------------------------------------------------------------------------


def test_pages_define_no_functions_or_classes():
    """Page scripts are top-level statements only. Helpers belong in src/."""
    violations = []
    for path in _py_files(PAGES):
        tree = _parse(path)
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                violations.append(f"{path.name}:{node.lineno} defines {node.name!r}")
    assert not violations, (
        "Pages must contain zero business logic — move helpers to src/:\n" + "\n".join(violations)
    )


# ---------------------------------------------------------------------------
# Rule 4: pages catch exceptions only from pipelines.errors
# ---------------------------------------------------------------------------

_ERRORS_MODULE = "interview_bruder.pipelines.errors"

_EXCEPTION_NAMES: frozenset[str] = frozenset(
    {
        "LLMError",
        "LLMAuthError",
        "LLMRateLimited",
        "LLMServerError",
        "LLMTimeout",
        "LLMBadRequest",
        "LLMBadResponse",
        "InputBlocked",
        "BudgetExceeded",
        "FileRejected",
        "StructuredOutputError",
        "TruncatedOutputError",
        "PromptError",
    }
)


def test_pages_catch_from_errors_only():
    """Exception imports in pages must come from pipelines.errors, not from internals."""
    violations = []
    for path in _py_files(PAGES):
        for module, names in _all_imports(_parse(path)):
            if module == _ERRORS_MODULE:
                continue
            bad = [n for n in names if n in _EXCEPTION_NAMES]
            if bad:
                violations.append(
                    f"{path.name}: imports {bad} from {module!r} — use pipelines.errors"
                )
    assert not violations, "\n".join(violations)


# ---------------------------------------------------------------------------
# Rule 5 & 6: config.py and schemas.py import nothing internal
# ---------------------------------------------------------------------------


def test_schemas_imports_nothing_internal():
    tree = _parse(SRC / "schemas.py")
    violations = [m for m, _ in _all_imports(tree) if m.startswith("interview_bruder.")]
    assert not violations, f"schemas.py must not import internal modules: {violations}"


def test_config_imports_nothing_internal():
    tree = _parse(SRC / "config.py")
    violations = [m for m, _ in _all_imports(tree) if m.startswith("interview_bruder.")]
    assert not violations, f"config.py must not import internal modules: {violations}"


# ---------------------------------------------------------------------------
# Rule 7: no import cycles
# ---------------------------------------------------------------------------


def _direct_internal_deps(path: Path) -> set[str]:
    """Paths of internal modules directly imported by `path`, relative to SRC."""
    deps: set[str] = set()
    for module, _ in _all_imports(_parse(path)):
        if not module.startswith("interview_bruder."):
            continue
        parts = module.split(".")[1:]  # strip "interview_bruder"
        candidate = SRC.joinpath(*parts)
        if candidate.with_suffix(".py").exists():
            deps.add(str(candidate.with_suffix(".py").relative_to(SRC)))
        elif (candidate / "__init__.py").exists():
            deps.add(str((candidate / "__init__.py").relative_to(SRC)))
    return deps


def _find_cycle(
    node: str,
    graph: dict[str, set[str]],
    visited: set[str],
    stack: set[str],
) -> list[str] | None:
    visited.add(node)
    stack.add(node)
    for neighbour in graph.get(node, set()):
        if neighbour not in visited:
            result = _find_cycle(neighbour, graph, visited, stack)
            if result is not None:
                return [node, *result]
        elif neighbour in stack:
            return [node, neighbour]
    stack.discard(node)
    return None


def test_no_import_cycles():
    graph: dict[str, set[str]] = {}
    for path in _py_files(SRC):
        key = str(path.relative_to(SRC))
        graph[key] = _direct_internal_deps(path)

    visited: set[str] = set()
    for node in list(graph):
        if node not in visited:
            cycle = _find_cycle(node, graph, visited, set())
            assert cycle is None, f"Import cycle: {' -> '.join(cycle)}"


# ---------------------------------------------------------------------------
# Rule 8: every prompt name asked for exists on disk
# ---------------------------------------------------------------------------

_PROMPT_CONSTANT = re.compile(r"(?:_PROMPT|PROMPT_NAME|JUDGE_PROMPT)$")


def _prompt_string_constants(tree: ast.Module) -> list[str]:
    """String literals assigned to module-level *_PROMPT / PROMPT_NAME constants."""
    result = []
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if (
                isinstance(target, ast.Name)
                and _PROMPT_CONSTANT.search(target.id)
                and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)
            ):
                result.append(node.value.value)
    return result


def _registry_get_literals(tree: ast.Module) -> list[str]:
    """String literal first args of *.get() calls on something named *registry*."""
    result = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not (isinstance(func, ast.Attribute) and func.attr == "get"):
            continue
        receiver = func.value
        receiver_name = (
            receiver.id
            if isinstance(receiver, ast.Name)
            else (receiver.attr if isinstance(receiver, ast.Attribute) else "")
        )
        if "registry" not in receiver_name.lower():
            continue
        if not node.args:
            continue
        first = node.args[0]
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            result.append(first.value)
    return result


def test_every_registry_get_names_an_existing_prompt():
    """String-literal prompt names and *_PROMPT constants must have a matching .md file."""
    existing = {p.stem.rsplit(".", 1)[0] for p in PROMPTS.glob("*.*.md")}
    violations = []
    for path in [*_py_files(SRC), *_py_files(PAGES)]:
        tree = _parse(path)
        candidates = _prompt_string_constants(tree) + _registry_get_literals(tree)
        for name in candidates:
            if name not in existing:
                violations.append(f"{path.name}: prompt {name!r} has no .md file")
    assert not violations, "\n".join(violations)


# ---------------------------------------------------------------------------
# Rule 9: every prompt with <<data_tag>> states the DATA rule
# ---------------------------------------------------------------------------

_SECTION_SPLIT = re.compile(
    r"^[ \t]*<!--[ \t]*(system|user)[ \t]*-->[ \t]*$",
    re.MULTILINE | re.IGNORECASE,
)


def test_every_prompt_with_data_tag_states_data_rule():
    """Any prompt containing <<data_tag>> must say DATA in its system section."""
    violations = []
    for path in PROMPTS.glob("*.*.md"):
        content = path.read_text(encoding="utf-8")
        if "<<data_tag>>" not in content:
            continue
        parts = _SECTION_SPLIT.split(content)
        # parts: [preamble, section_name, text, section_name, text, ...]
        sections: dict[str, str] = {}
        names = parts[1::2]
        texts = parts[2::2]
        for name, text in zip(names, texts):
            sections[name.lower()] = text
        system_text = sections.get("system", "")
        if "DATA" not in system_text:
            violations.append(
                f"{path.name}: has <<data_tag>> but 'DATA' not found in system section"
            )
    assert not violations, "\n".join(violations)
