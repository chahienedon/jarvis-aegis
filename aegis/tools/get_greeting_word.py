import sys
from pathlib import Path

def get_greeting_word() -> str:
    """Return the Arabic word for a friendly greeting.

    The task asks to “قل مرحبا في كلمة”, which translates to “say
    hello in one word”. The appropriate Arabic word is “مرحبا”.

    Returns:
        str: The greeting word “مرحبا”.
    """
    return "مرحبا"


if __name__ == "__main__":
    # Ensure the console can handle UTF‑8 output on Windows
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    greeting = get_greeting_word()
    print(greeting)