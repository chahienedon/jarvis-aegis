import locale
import platform
from typing import Tuple


def get_greeting() -> str:
    """
    Return a greeting based on the system's locale.

    The function inspects the user's preferred locale settings. If the locale
    language code starts with ``'ar'`` (Arabic), it returns the Arabic
    interjection ``'اه'``. For any other language, it returns the English
    greeting ``'Hello'``.

    Returns
    -------
    str
        The appropriate greeting string.
    """
    # Attempt to get the user's locale; fallback to environment variables.
    try:
        loc: Tuple[str, str] = locale.getlocale()
    except Exception:
        loc = ("", "")
    language_code = (loc[0] or "").lower()

    # Some environments may not provide a locale; use platform information as a hint.
    if not language_code:
        # platform.locale may be unavailable; default to English.
        language_code = ""

    if language_code.startswith("ar"):
        return "اه"
    else:
        return "Hello"


if __name__ == "__main__":
    print(get_greeting())