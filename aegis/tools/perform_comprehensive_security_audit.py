import re
import sys
import textwrap
from pathlib import Path
from typing import List, Dict


def perform_security_audit() -> str:
    """
    Scan the Aegis codebase for common security issues.
    """
    # Determine the codebase root — prefer /app, then the script's parent,
    # then cwd.  Limit depth to avoid runaway traversal.
    candidates = [
        Path("/app"),
        Path(__file__).resolve().parent,
        Path.cwd(),
    ]
    base: Path | None = None
    for c in candidates:
        if c.is_dir():
            base = c
            break
    if base is None:
        return "ERROR: Could not determine codebase root."

    MAX_DEPTH = 4          # don't recurse deeper than 4 levels
    MAX_FILES = 5000       # safety cap

    def _bounded_rglob(root: Path, ext: str):
        """Yield files matching *ext* without exceeding depth/file limits."""
        root_str_len = len(str(root))
        stack = [(root, 0)]
        count = 0
        while stack:
            d, depth = stack.pop()
            if depth > MAX_DEPTH:
                continue
            try:
                for entry in d.iterdir():
                    if entry.is_file() and entry.suffix == ext:
                        yield entry
                        count += 1
                        if count >= MAX_FILES:
                            return
                    elif entry.is_dir() and not entry.name.startswith('.'):
                        stack.append((entry, depth + 1))
            except PermissionError:
                continue

    # ── Helper regexes ─────────────────────────────────────────────────
    secret_patterns = [
        re.compile(
            r'(?i)(aws_secret_access_key|aws_access_key_id|api_key|'
            r'secret_key|password|token)\s*=\s*["\']([^"\']{8,})["\']'
        ),
        re.compile(r'AKIA[0-9A-Z]{16}'),
        re.compile(r'eyJ[0-9A-Za-z_-]+\.eyJ[0-9A-Za-z_-]+\.[0-9A-Za-z_-]+'),
    ]

    sql_injection_patterns = [
        re.compile(r'\bexecute\(\s*f[\'"]'),
        re.compile(r'\bexecute\(\s*["\'].*%.*["\']'),
        re.compile(r'\bexecute\(\s*["\'].*\.format\('),
        re.compile(r'\bexecute\(\s*["\'].*\+\s*[^)]+'),
    ]

    file_op_patterns = [
        re.compile(r'\bopen\(\s*([^\s\'"][\w.]+)'),
        re.compile(r'\bPath\(\s*([^\s\'"][\w.]+)\s*\)\.open\('),
    ]

    subprocess_patterns = [
        re.compile(r'\bsubprocess\.(run|Popen|call|check_call|check_output)\('),
        re.compile(r'\bos\.system\('),
        re.compile(r'\bos\.popen\('),
    ]

    eval_exec_patterns = [
        re.compile(r'\beval\('),
        re.compile(r'\bexec\('),
    ]

    # ── Containers for findings ────────────────────────────────────────
    findings: Dict[str, List[Dict[str, str]]] = {
        "hardcoded_secrets": [],
        "sql_injection": [],
        "path_traversal": [],
        "subprocess_sanitization": [],
        "eval_exec": [],
    }

    # ── Scan all Python files ──────────────────────────────────────────
    file_count = 0
    for file_path in _bounded_rglob(base, ".py"):
        file_count += 1
        try:
            content = file_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue

        lines = content.splitlines()
        rel = str(file_path.relative_to(base)) if file_path.is_relative_to(base) else str(file_path)

        # 1. Hard-coded secrets
        for idx, line in enumerate(lines, start=1):
            for pat in secret_patterns:
                if pat.search(line):
                    findings["hardcoded_secrets"].append({
                        "file": rel, "line": str(idx), "snippet": line.strip()
                    })
                    break

        # 2. SQL injection (only in database.py files)
        if file_path.name == "database.py":
            for idx, line in enumerate(lines, start=1):
                for pat in sql_injection_patterns:
                    if pat.search(line):
                        findings["sql_injection"].append({
                            "file": rel, "line": str(idx), "snippet": line.strip()
                        })
                        break

        # 3. Path-traversal prone file operations
        for idx, line in enumerate(lines, start=1):
            for pat in file_op_patterns:
                if pat.search(line):
                    findings["path_traversal"].append({
                        "file": rel, "line": str(idx), "snippet": line.strip()
                    })
                    break

        # 4. Subprocess calls without obvious sanitization
        for idx, line in enumerate(lines, start=1):
            for pat in subprocess_patterns:
                match = pat.search(line)
                if match:
                    has_unsafe = any(
                        sym in line
                        for sym in ("%", '+', "f\"", "f'", ".format", "{")
                    )
                    findings["subprocess_sanitization"].append({
                        "file": rel, "line": str(idx),
                        "snippet": line.strip(),
                        "unsafe": str(has_unsafe),
                    })
                    break

        # 5. eval / exec
        for idx, line in enumerate(lines, start=1):
            for pat in eval_exec_patterns:
                if pat.search(line):
                    findings["eval_exec"].append({
                        "file": rel, "line": str(idx), "snippet": line.strip()
                    })
                    break

    # ── Build report ───────────────────────────────────────────────────
    def _format_section(
        title: str, items: List[Dict[str, str]], recommendation: str
    ) -> str:
        sep = "-" * len(title)
        if not items:
            return f"{title}\n{sep}\nNo issues found.\n"
        block = [f"{title}\n{sep}"]
        for i, e in enumerate(items, 1):
            block.append(f"{i}. {e['file']}:{e['line']}\n   {e['snippet']}")
        block.append("\nRecommendation:\n" + textwrap.indent(recommendation, "  "))
        return "\n".join(block) + "\n"

    report_parts = [
        _format_section(
            "1. Hard-coded Secrets",
            findings["hardcoded_secrets"],
            "Move secrets to environment variables or a secret manager. "
            "Never commit them to source control.",
        ),
        _format_section(
            "2. Potential SQL Injection in database.py",
            findings["sql_injection"],
            "Use parameterised queries (cursor.execute(sql, params)) "
            "instead of string interpolation.",
        ),
        _format_section(
            "3. Path-Traversal Prone File Operations",
            findings["path_traversal"],
            "Validate and normalise all external paths using Path.resolve() "
            "and restrict them to an allowed directory.",
        ),
        _format_section(
            "4. Subprocess Calls Without Proper Sanitization",
            findings["subprocess_sanitization"],
            "Pass command arguments as a list and avoid shell=True. "
            "Validate any user-supplied data before inclusion.",
        ),
        _format_section(
            "5. Use of eval/exec on Non-Literal Input",
            findings["eval_exec"],
            "Eliminate eval/exec where possible. If required, "
            "ensure inputs are strictly validated or use a safe sandbox.",
        ),
    ]

    header = (
        f"Aegis Security Audit Report\n"
        f"===========================\n"
        f"Codebase root : {base}\n"
        f"Files scanned : {file_count}\n\n"
    )
    return header + "\n".join(report_parts)


if __name__ == "__main__":
    report = perform_security_audit()
    print(report)