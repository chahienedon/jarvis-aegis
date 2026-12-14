import json
import sys
from typing import Dict

def describe_arabic_phrase() -> Dict[str, str]:
    """Return the original Arabic phrase and its English translation.

    The phrase *"هذه ليست الة حسابة"* means *"This is not a calculator"*.
    The function provides both the original text and the translation in a
    dictionary, which can be easily serialized or displayed.

    Returns:
        dict: Mapping with keys ``original`` and ``translation``.
    """
    original = "هذه ليست الة حسابة"
    translation = "This is not a calculator"
    return {"original": original, "translation": translation}


if __name__ == "__main__":
    # Ensure the console can handle UTF‑8 output (especially on Windows)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except AttributeError:
        # Fallback for environments where reconfigure is unavailable
        pass

    result = describe_arabic_phrase()
    # Pretty‑print the result as JSON for readability
    print(json.dumps(result, ensure_ascii=False, indent=2))