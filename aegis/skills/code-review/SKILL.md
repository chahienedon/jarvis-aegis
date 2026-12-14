---
name: code-review
version: 1.0.0
description: Code review, refactoring, and quality analysis
author: Aegis Team
tools: [read, edit, grep, glob, bash]
triggers: [review, refactor, code quality, clean up, optimize, lint, fix]
category: devops
---
# Code Review Skill

Use this skill when reviewing, refactoring, or improving existing code.

## Review Checklist

1. **Correctness**: Does the code do what it claims? Are edge cases handled?
2. **Readability**: Are names meaningful? Is logic easy to follow?
3. **Security**: Are inputs validated? Any injection risks? Secrets exposed?
4. **Performance**: Any unnecessary allocations, N+1 queries, or blocking I/O?
5. **Tests**: Does the change include or require tests? Are existing tests sufficient?
6. **Error Handling**: Are errors caught and handled appropriately?

## Refactoring Guidelines

- Preserve existing behavior unless explicitly asked to change it.
- Follow the project's existing code style and conventions.
- Break large functions into smaller, testable units.
- Remove dead code and unused imports.
- Use type hints where the project uses them.

## Output Format

For each issue found, provide:
- File and line reference
- Severity (critical / warning / suggestion)
- Description of the issue
- Recommended fix with code snippet
