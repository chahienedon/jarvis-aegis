import sys


def say_hello_quickly() -> str:
    """Return a short, friendly greeting immediately.

    The greeting is computed and returned with no external dependencies
    or delays, satisfying use cases that require a fast, simple hello.

    Returns:
        A single-line greeting string.
    """
    return "Hello!"


if __name__ == "__main__":
    print(say_hello_quickly())
    sys.stdout.flush()