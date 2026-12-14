---
id: ea22f64dfebef1c0
title: برمج الة حاسبة بسيطة
tags:
- source:aegis
scope: project
source_harness: aegis
target_harness: any
created_at: '2026-07-28T17:38:01+00:00'
updated_at: '2026-07-28T17:38:01+00:00'
metadata:
  experience: true
  tool_module: compute_sample_calculations
---

import ast
import math
from typing import Dict, List


def _safe_eval(node: ast.AST) -> float:
    """Recursively evaluate an AST node containing a simple arithmetic expression.

    Supported:
        - Binary operators: +, -, *, /, //, %, ** (exponent)
        - Unary operators: +, -
        - Parentheses (via nested expressions)
        - Calls to a whitelist of math functions (e.g., sqrt, sin)

    Raises:
        ValueError: If the expression contains disallowed constructs.
    """
    if i
