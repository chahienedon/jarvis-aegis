"""
Self-contained script that greets the user.
"""

from __future__ import annotations


def greet() -> str:
    """Return a friendly greeting.

    Returns:
        A string containing the greeting message.
    """
    return "hi"


if __name__ == "__main__":
    print(greet())