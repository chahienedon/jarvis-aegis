"""Dynamic tool discovery, synthesis persistence, and loading for Aegis.

The :class:`ToolsManager` is Aegis's registry of *synthesized* Python helper
functions. It performs three jobs:

* **Scan** — statically parse every ``*.py`` file under the tools directory with
  the :mod:`ast` module (never importing them) to build a catalogue of the
  top-level functions they expose, complete with signatures and docstrings. This
  catalogue is fed into the LLM system prompt so the model knows which reusable
  tools already exist.
* **Save** — persist a freshly generated helper to ``tools/<module_name>.py``,
  sanitizing the module name to a filesystem/identifier-safe value and refusing
  any path that would escape the tools directory.
* **Load** — import a saved tool on demand via :mod:`importlib` and hand back the
  module object or a specific callable.

Only :mod:`ast` (static analysis) is used while scanning, so a syntactically
broken tool file never crashes the scan — it is logged and skipped. Actual code
execution is confined to :func:`ToolsManager.load_module` /
:func:`ToolsManager.get_callable`, which are only called for trusted, already
validated tools.

This module depends solely on the Python standard library, so it imports and
runs regardless of which optional third-party packages are installed.
"""

from __future__ import annotations

import ast
import importlib
import keyword
import logging
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Callable, List, Optional

logger = logging.getLogger("aegis.tools_mgr")

# Files that are never treated as importable tools even though they live in the
# tools directory.
_SKIP_STEMS = frozenset({"__init__"})


@dataclass
class ToolFunction:
    """A single top-level function discovered inside a tool module.

    Attributes:
        name: The bare function name (e.g. ``"web_search"``).
        signature: A rendered signature including the name and parameters, e.g.
            ``"web_search(query: str, max_results: int = 5)"``.
        docstring: The function's docstring (cleaned). May be an empty string.
        module_name: The module stem, importable as ``tools.<module_name>``.
        file_path: Absolute path to the ``.py`` file the function lives in.
        is_async: ``True`` when the function is declared with ``async def``.
        enabled: ``True`` when the tool is active and available for execution.
    """

    name: str
    signature: str
    docstring: str
    module_name: str
    file_path: str
    is_async: bool = False
    enabled: bool = True


class ToolsManager:
    """Discover, persist, and load Aegis's synthesized tool functions.

    The manager operates on a single directory (``tools/``). Scanning is purely
    static (``ast``) and therefore side-effect free; importing only happens when
    a caller explicitly asks to load a module or fetch a callable.

    Args:
        tools_dir: Directory that holds the tool ``*.py`` files. It does not need
            to exist yet; :meth:`save_tool` will create it on demand.
    """

    def __init__(self, tools_dir: Path) -> None:
        """Initialize the manager for a given tools directory."""
        self.tools_dir: Path = Path(tools_dir)
        self.state_file: Path = self.tools_dir.parent / "memory" / "tool_states.json"
        self.disabled_tools: set[str] = self._load_disabled_tools()

    def _load_disabled_tools(self) -> set[str]:
        if self.state_file.exists():
            try:
                import json
                data = json.loads(self.state_file.read_text(encoding="utf-8"))
                return set(data.get("disabled", []))
            except Exception as exc:
                logger.warning("Could not read tool states file: %s", exc)
        return set()

    def _save_disabled_tools(self) -> None:
        try:
            import json
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            data = {"disabled": sorted(list(self.disabled_tools))}
            tmp = self.state_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
            tmp.replace(self.state_file)
        except Exception as exc:
            logger.error("Failed to save tool states: %s", exc)

    def is_enabled(self, module_name: str) -> bool:
        return module_name not in self.disabled_tools

    def set_tool_enabled(self, module_name: str, enabled: bool) -> bool:
        clean_name = module_name.strip()
        if enabled:
            self.disabled_tools.discard(clean_name)
        else:
            self.disabled_tools.add(clean_name)
        self._save_disabled_tools()
        return self.is_enabled(clean_name)

    def toggle_tool(self, module_name: str) -> bool:
        current = self.is_enabled(module_name)
        return self.set_tool_enabled(module_name, not current)

    # ------------------------------------------------------------------ #
    # Scanning (static, import-free)
    # ------------------------------------------------------------------ #
    def scan(self, include_disabled: bool = True) -> List[ToolFunction]:
        """Statically parse every tool file and list its top-level functions.

        Each ``*.py`` in the tools directory (excluding ``__init__.py`` and any
        file whose stem starts with an underscore) is parsed with :mod:`ast`
        *without importing it*. Top-level ``def``/``async def`` statements are
        collected; private helpers (names beginning with ``_``) are omitted from
        the catalogue.

        A file that fails to parse (e.g. a syntax error) is logged at WARNING
        level and skipped — it never aborts the whole scan.

        Returns:
            A list of :class:`ToolFunction` records, ordered by file name and
            then by source order within each file.
        """
        results: List[ToolFunction] = []
        if not self.tools_dir.exists():
            logger.debug("Tools directory %s does not exist yet.", self.tools_dir)
            return results

        for py_file in sorted(self.tools_dir.glob("*.py")):
            stem = py_file.stem
            if stem in _SKIP_STEMS or stem.startswith("_"):
                continue

            is_tool_enabled = self.is_enabled(stem)
            if not include_disabled and not is_tool_enabled:
                continue

            try:
                source = py_file.read_text(encoding="utf-8")
            except OSError as exc:
                logger.warning("Could not read tool file %s: %s", py_file, exc)
                continue

            try:
                tree = ast.parse(source, filename=str(py_file))
            except SyntaxError as exc:
                logger.warning(
                    "Skipping tool file %s due to a syntax error: %s", py_file, exc
                )
                continue

            file_path = str(py_file.resolve())
            for node in tree.body:  # top-level statements only
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                if node.name.startswith("_"):
                    continue  # private helper — not exposed as a tool
                try:
                    signature = self._build_signature(node)
                except Exception as exc:  # pragma: no cover - defensive
                    logger.warning(
                        "Could not render signature for %s in %s: %s",
                        node.name,
                        py_file,
                        exc,
                    )
                    signature = f"{node.name}(...)"

                docstring = ast.get_docstring(node) or ""
                results.append(
                    ToolFunction(
                        name=node.name,
                        signature=signature,
                        docstring=docstring.strip(),
                        module_name=stem,
                        file_path=file_path,
                        is_async=isinstance(node, ast.AsyncFunctionDef),
                        enabled=is_tool_enabled,
                    )
                )

        return results

    def render_available_functions(self, max_chars: int = 3000) -> str:
        """Render the scanned tool catalogue as an LLM/human readable string.

        The output lists one entry per discovered function grouped by module,
        each with its rendered signature and the first line of its docstring.
        Suitable for embedding directly in the Brain's system prompt.

        Args:
            max_chars: Maximum characters for the output. Truncates with
                a note if the catalogue exceeds this limit.

        Returns:
            A formatted multi-line string. When no tools exist, a short
            placeholder sentence is returned instead.
        """
        tools = self.scan(include_disabled=False)
        if not tools:
            return "No reusable tools are available yet."

        lines: List[str] = ["Available tools (import as tools.<module>):", ""]
        current_module: Optional[str] = None
        char_count = 0
        truncated = False
        for tool in tools:
            if tool.module_name != current_module:
                current_module = tool.module_name
                entry = f"[tools.{tool.module_name}]\n"
            else:
                entry = ""

            prefix = "async def " if tool.is_async else "def "
            entry += f"  {prefix}{tool.signature}\n"
            summary = tool.docstring.splitlines()[0].strip() if tool.docstring else ""
            entry += f"      {summary}\n" if summary else "      (no description)\n"

            if char_count + len(entry) > max_chars:
                truncated = True
                break
            lines.append(entry)
            char_count += len(entry)

        result = "\n".join(lines)
        if truncated:
            result += f"\n... ({len(tools) - len(lines) + 2} more tools omitted — use specific tool names)"
        return result

    # ------------------------------------------------------------------ #
    # Persistence
    # ------------------------------------------------------------------ #
    def save_tool(
        self, module_name: str, code: str, *, overwrite: bool = True
    ) -> Path:
        """Write generated tool ``code`` to ``tools/<module_name>.py``.

        The module name is sanitized to a valid, path-component-free Python
        identifier before being used as a filename, which also prevents path
        traversal. As an additional safeguard the resolved destination is
        verified to sit directly inside the tools directory.

        Args:
            module_name: Desired module name (a function/tool name works well).
                Any path separators, extensions, or illegal identifier
                characters are stripped or replaced.
            code: The full Python module source to write.
            overwrite: When ``False``, raise :class:`FileExistsError` instead of
                replacing an existing file.

        Returns:
            The absolute :class:`~pathlib.Path` of the written file.

        Raises:
            ValueError: If a safe module name cannot be derived, or the resolved
                target would escape the tools directory.
            FileExistsError: If the file exists and ``overwrite`` is ``False``.
            OSError: If the file cannot be written.
        """
        safe_name = self._sanitize_module_name(module_name)
        tools_root = self.tools_dir.resolve()
        target = (tools_root / f"{safe_name}.py").resolve()

        # Defence in depth: the destination must live *directly* in tools_dir.
        if target.parent != tools_root:
            raise ValueError(
                f"Refusing to write tool outside of {tools_root}: {target}"
            )

        if target.exists() and not overwrite:
            raise FileExistsError(f"Tool module already exists: {target}")

        tools_root.mkdir(parents=True, exist_ok=True)
        target.write_text(
            self._ensure_first_party_importable(code), encoding="utf-8"
        )
        importlib.invalidate_caches()  # let the new file be importable at once
        logger.info("Saved tool module to %s", target)
        return target

    _BOOTSTRAP_MARKER = "# aegis:path-bootstrap"

    @staticmethod
    def _ensure_first_party_importable(code: str) -> str:
        """Prepend a tiny ``sys.path`` bootstrap when a tool imports first-party
        packages, so the saved file runs both through Aegis and standalone.

        Aegis executes tools with the project root on ``PYTHONPATH``; running a
        tool directly (``python tools/x.py``) only puts ``tools/`` on the path,
        so ``from tools.sys_info import ...`` would fail. This inserts the
        project root (the parent of ``tools/``) at import time. It is idempotent
        and is placed AFTER any ``from __future__`` imports to stay valid.

        Args:
            code: The tool's module source.

        Returns:
            The source, unchanged unless it imports ``tools.*`` / ``core.*`` and
            lacks the bootstrap already.
        """
        if ToolsManager._BOOTSTRAP_MARKER in code:
            return code
        if not re.search(
            r"^\s*(?:from|import)\s+(?:tools|core)[\s.]", code, re.MULTILINE
        ):
            return code

        bootstrap = (
            f"{ToolsManager._BOOTSTRAP_MARKER} — resolve tools.*/core.* imports "
            "when run standalone\n"
            "import os as _aegis_os, sys as _aegis_sys\n"
            "_aegis_sys.path.insert(0, _aegis_os.path.dirname("
            "_aegis_os.path.dirname(_aegis_os.path.abspath(__file__))))\n"
            "# ---\n"
        )
        lines = code.splitlines(keepends=True)
        future_idx = -1
        for i, line in enumerate(lines):
            if line.lstrip().startswith("from __future__ import"):
                future_idx = i
        insert_at = future_idx + 1 if future_idx >= 0 else 0
        lines.insert(insert_at, bootstrap)
        return "".join(lines)

    # ------------------------------------------------------------------ #
    # Loading (import-time execution — trusted tools only)
    # ------------------------------------------------------------------ #
    def load_module(self, module_name: str) -> ModuleType:
        """Import ``tools.<module_name>`` and return the module object.

        If the module is already imported it is reloaded so that freshly saved
        code is picked up. The tools directory's parent is placed on
        :data:`sys.path` when necessary so the ``tools`` package resolves even
        when Aegis is not launched via ``main.py``.

        Args:
            module_name: The tool module stem (sanitized before import).

        Returns:
            The imported module object.

        Raises:
            ImportError: If the module cannot be found or imported.
        """
        safe_name = self._sanitize_module_name(module_name)
        dotted = f"tools.{safe_name}"

        self._ensure_import_path()
        importlib.invalidate_caches()

        try:
            existing = sys.modules.get(dotted)
            if existing is not None:
                return importlib.reload(existing)
            return importlib.import_module(dotted)
        except ImportError as exc:
            raise ImportError(
                f"Could not import tool module '{dotted}': {exc}"
            ) from exc

    def get_callable(self, module_name: str, func_name: str) -> Callable[..., object]:
        """Import a tool module and return one of its callables by name.

        Args:
            module_name: The tool module stem.
            func_name: The name of the callable to fetch from the module.

        Returns:
            The requested callable object.

        Raises:
            ImportError: If the module cannot be imported.
            AttributeError: If the module has no attribute ``func_name``.
            TypeError: If the named attribute exists but is not callable.
        """
        module = self.load_module(module_name)
        try:
            obj = getattr(module, func_name)
        except AttributeError as exc:
            raise AttributeError(
                f"Tool module '{module.__name__}' has no function "
                f"'{func_name}'."
            ) from exc
        if not callable(obj):
            raise TypeError(
                f"Attribute '{func_name}' of '{module.__name__}' is not callable."
            )
        return obj

    def list_modules(self) -> List[str]:
        """List the importable tool module stems in the tools directory.

        Returns:
            Sorted module names (file stems), excluding ``__init__`` and any
            file whose stem begins with an underscore.
        """
        if not self.tools_dir.exists():
            return []
        modules: List[str] = []
        for py_file in sorted(self.tools_dir.glob("*.py")):
            stem = py_file.stem
            if stem in _SKIP_STEMS or stem.startswith("_"):
                continue
            modules.append(stem)
        return modules

    # ------------------------------------------------------------------ #
    # Internal helpers
    # ------------------------------------------------------------------ #
    def _ensure_import_path(self) -> None:
        """Ensure the tools package's parent directory is on ``sys.path``."""
        root = str(self.tools_dir.resolve().parent)
        if root not in sys.path:
            sys.path.insert(0, root)
            logger.debug("Added %s to sys.path for tool imports.", root)

    @staticmethod
    def _sanitize_module_name(module_name: str) -> str:
        """Convert an arbitrary string into a safe, path-free identifier.

        Path components are dropped (preventing traversal), a trailing ``.py``
        extension is removed, illegal identifier characters are replaced with
        underscores, a leading digit is prefixed with ``_``, and Python keywords
        are suffixed with ``_``.

        Args:
            module_name: The requested module name.

        Returns:
            A valid Python identifier safe to use as a filename stem.

        Raises:
            ValueError: If no non-empty identifier can be derived.
        """
        raw = str(module_name).strip()
        # Drop any directory components to defeat path traversal (e.g. ../x).
        raw = Path(raw).name
        if raw.endswith(".py"):
            raw = raw[:-3]

        cleaned = re.sub(r"\W", "_", raw)
        cleaned = cleaned.strip("_") or cleaned  # avoid stripping to empty below

        if not cleaned or cleaned == "_" * len(cleaned):
            raise ValueError(
                f"Cannot derive a valid module name from {module_name!r}."
            )
        if cleaned[0].isdigit():
            cleaned = f"_{cleaned}"
        if keyword.iskeyword(cleaned):
            cleaned = f"{cleaned}_"
        return cleaned

    @classmethod
    def _build_signature(
        cls, func: "ast.FunctionDef | ast.AsyncFunctionDef"
    ) -> str:
        """Render a function's signature string from its ``ast`` node.

        Handles positional-only (``/``), regular, ``*args``, keyword-only
        (``*`` marker), and ``**kwargs`` parameters, including annotations and
        default values. Defaults that are not literals are rendered as
        ``<default>``.

        Args:
            func: A parsed ``FunctionDef`` or ``AsyncFunctionDef`` node.

        Returns:
            The signature including the function name, e.g.
            ``"web_search(query: str, max_results: int = 5)"``.
        """
        args = func.args
        parts: List[str] = []

        positional = list(args.posonlyargs) + list(args.args)
        pos_defaults = list(args.defaults)
        # Defaults align to the tail of the positional parameters.
        default_offset = len(positional) - len(pos_defaults)
        default_map = {
            default_offset + i: node for i, node in enumerate(pos_defaults)
        }

        num_posonly = len(args.posonlyargs)
        for index, arg in enumerate(positional):
            parts.append(cls._format_arg(arg, default_map.get(index)))
            if num_posonly and index == num_posonly - 1:
                parts.append("/")

        if args.vararg is not None:
            parts.append("*" + cls._format_arg(args.vararg))
        elif args.kwonlyargs:
            parts.append("*")

        for arg, default in zip(args.kwonlyargs, args.kw_defaults):
            parts.append(cls._format_arg(arg, default))

        if args.kwarg is not None:
            parts.append("**" + cls._format_arg(args.kwarg))

        return f"{func.name}({', '.join(parts)})"

    @classmethod
    def _format_arg(cls, arg: ast.arg, default: Optional[ast.expr] = None) -> str:
        """Render one parameter, with optional annotation and default value.

        Args:
            arg: The ``ast.arg`` node for the parameter.
            default: The default-value expression node, or ``None``.

        Returns:
            The rendered parameter (e.g. ``"max_results: int = 5"``).
        """
        annotation = (
            cls._safe_unparse(arg.annotation) if arg.annotation is not None else ""
        )
        text = arg.arg
        if annotation:
            text += f": {annotation}"
        if default is not None:
            rendered = cls._render_default(default)
            text += f" = {rendered}" if annotation else f"={rendered}"
        return text

    @staticmethod
    def _render_default(node: ast.expr) -> str:
        """Render a default value, falling back to ``<default>`` for non-literals.

        Args:
            node: The AST expression node of the default value.

        Returns:
            A source-like rendering of a literal default, or ``"<default>"`` when
            the default is not a simple literal (e.g. a function call).
        """
        try:
            ast.literal_eval(node)  # succeeds only for literal constructs
        except Exception:
            return "<default>"
        return ToolsManager._safe_unparse(node) or "<default>"

    @staticmethod
    def _safe_unparse(node: Optional[ast.AST]) -> str:
        """Unparse an AST node to source, tolerating unavailable/failed unparse.

        Args:
            node: The AST node to render, or ``None``.

        Returns:
            The rendered source string, an empty string for ``None``, or a
            ``"<expr>"`` placeholder if unparsing is unavailable or fails.
        """
        if node is None:
            return ""
        unparse = getattr(ast, "unparse", None)
        if unparse is None:  # pragma: no cover - Python < 3.9
            return "<expr>"
        try:
            return unparse(node)
        except Exception:  # pragma: no cover - defensive
            return "<expr>"


if __name__ == "__main__":  # pragma: no cover - manual smoke test
    # Allow direct execution (``python core/tools_mgr.py``) for a quick demo by
    # putting the Aegis root on sys.path before importing the config helper.
    _root = Path(__file__).resolve().parent.parent
    if str(_root) not in sys.path:
        sys.path.insert(0, str(_root))

    logging.basicConfig(
        level=logging.INFO, format="%(levelname)s %(name)s: %(message)s"
    )

    tools_dir: Path
    try:
        from core.config import Config

        tools_dir = Config.load().tools_path()
    except Exception as exc:  # noqa: BLE001 - demo fallback only
        tools_dir = _root / "tools"
        print(f"[tools_mgr] Config unavailable ({exc}); scanning {tools_dir}")

    manager = ToolsManager(tools_dir)
    print(f"Scanning tools in: {tools_dir}\n")
    print(manager.render_available_functions())
    print("\nImportable modules:", manager.list_modules())
