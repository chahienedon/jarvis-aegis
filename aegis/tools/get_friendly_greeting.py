# aegis:path-bootstrap — resolve tools.*/core.* imports when run standalone
import os as _aegis_os, sys as _aegis_sys
_aegis_sys.path.insert(0, _aegis_os.path.dirname(_aegis_os.path.dirname(_aegis_os.path.abspath(__file__))))
# ---
#!/usr/bin/env python3
"""
Provide a friendly greeting in the system's locale.

This script defines a single function `get_friendly_greeting` that uses the
`tools.get_greeting.get_greeting` helper to obtain an appropriate greeting
based on the operating system's locale settings. When run as a script, it
prints the greeting to standard output.
"""

from tools.get_greeting import get_greeting


def get_friendly_greeting() -> str:
    """
    Return a locale‑aware greeting string.

    The function delegates to the `tools.get_greeting.get_greeting` utility,
    which determines the appropriate greeting (e.g., "Hello", "مرحبا", etc.)
    based on the system's locale.

    Returns:
        str: A greeting appropriate for the current locale.
    """
    return get_greeting()


if __name__ == "__main__":
    print(get_friendly_greeting())