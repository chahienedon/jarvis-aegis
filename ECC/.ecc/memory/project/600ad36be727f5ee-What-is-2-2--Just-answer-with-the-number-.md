---
id: 600ad36be727f5ee
title: What is 2+2? Just answer with the number.
tags:
- what
- just
- answer
- number
- source:aegis
scope: project
source_harness: aegis
target_harness: any
created_at: '2026-07-28T17:38:01+00:00'
updated_at: '2026-07-28T17:38:01+00:00'
metadata:
  experience: true
  tool_module: compute_sum
---

"""Simple script to compute 2 + 2 and output the result."""

def compute_sum():
    """Return the sum of 2 and 2.

    This function performs a trivial arithmetic operation and returns the
    integer result. No external resources or inputs are required.

    Returns:
        int: The result of 2 + 2, which is 4.
    """
    return 2 + 2


if __name__ == "__main__":
    result = compute_sum()
    print(result)
