---
id: 7266b9048465dc1c
title: 'Perform a comprehensive security audit of the Aegis codebase: 1) Scan all
  Python files for hardcoded secrets, API keys, or credentials. 2) Check for SQL injection
  vulnerabilities in database.py. 3) Verify all file operations have path traversal
  protection. 4) Check that all subprocess calls use proper sanitization. 5) Verify
  no eval/exec of untrusted input. Generate a detailed security report with findings
  and recommendations for each category.'
tags:
- perform
- comprehensive
- security
- audit
- aegis
- codebase
- scan
- python
- source:aegis
scope: project
source_harness: aegis
target_harness: any
created_at: '2026-07-28T17:38:01+00:00'
updated_at: '2026-07-28T17:38:01+00:00'
metadata:
  experience: true
  tool_module: perform_comprehensive_security_audit
---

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
   
