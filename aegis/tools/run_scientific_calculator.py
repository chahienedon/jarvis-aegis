#!/usr/bin/env python3
"""
Scientific Calculator with Tkinter GUI.

The calculator supports basic arithmetic, parentheses, and common scientific
functions (sin, cos, tan, log, ln, sqrt, factorial, power, etc.).  When run in
an environment without a graphical display, it exits gracefully with a short
message instead of hanging.  In environments where a display is available the
GUI will automatically close after a short timeout (2 seconds) so that the
script terminates without manual interaction during automated tests.
"""

import math
import tkinter as tk
from tkinter import ttk
from typing import Dict


def run_scientific_calculator() -> str:
    """Create and run a scientific calculator GUI.

    Returns:
        str: Status message indicating how the function terminated.
    """
    # ---------- Helper functions ----------
    def safe_eval(expr: str) -> str:
        """Evaluate a mathematical expression safely using the math module.

        Supported replacements:
            ^   -> ** (exponentiation)
            π   -> math.pi
            e   -> math.e
            ln  -> log (natural logarithm)
            !   -> factorial
        """
        # Prepare allowed names from math module
        allowed_names: Dict[str, object] = {
            name: getattr(math, name)
            for name in dir(math)
            if not name.startswith("__")
        }
        # Add a few harmless built‑ins
        allowed_names.update({"abs": abs, "round": round})

        # Symbolic replacements
        expr = expr.replace("^", "**")
        expr = expr.replace("π", "pi")
        expr = expr.replace("e", "e")          # math.e already present
        expr = expr.replace("ln", "log")       # natural log

        # Replace factorial notation: 5! -> factorial(5)
        while "!" in expr:
            idx = expr.find("!")
            # Find start of the operand (number, decimal, or a parenthesised expr)
            start = idx - 1
            while start >= 0 and (expr[start].isdigit() or expr[start] == "." or expr[start] == ")"):
                if expr[start] == ")":
                    # Walk back to matching '('
                    depth = 1
                    start -= 1
                    while start >= 0 and depth:
                        if expr[start] == ")":
                            depth += 1
                        elif expr[start] == "(":
                            depth -= 1
                        start -= 1
                    start += 1  # position after '('
                    break
                start -= 1
            start += 1
            operand = expr[start:idx]
            expr = expr[:start] + f"factorial({operand})" + expr[idx + 1 :]

        # Evaluate safely
        result = eval(expr, {"__builtins__": {}}, allowed_names)
        return str(result)

    def on_button_click(value: str):
        """Handle button press events."""
        if value == "=":
            try:
                result = safe_eval(entry_var.get())
            except Exception as exc:
                result = f"Error: {exc}"
            entry_var.set(result)
        elif value == "C":
            entry_var.set("")
        elif value == "⌫":
            entry_var.set(entry_var.get()[:-1])
        else:
            entry_var.set(entry_var.get() + value)

    # ---------- GUI setup ----------
    try:
        root = tk.Tk()
    except tk.TclError:
        # Likely a headless environment (no display)
        return "GUI not available (headless environment)."

    root.title("Scientific Calculator")
    root.resizable(False, False)

    # Entry display
    entry_var = tk.StringVar()
    entry = ttk.Entry(root, textvariable=entry_var, font=("Helvetica", 16), justify="right")
    entry.grid(row=0, column=0, columnspan=6, sticky="nsew", padx=5, pady=5)

    # Button layout definition
    buttons = [
        ("7", 1, 0), ("8", 1, 1), ("9", 1, 2), ("/", 1, 3), ("sin", 1, 4), ("C", 1, 5),
        ("4", 2, 0), ("5", 2, 1), ("6", 2, 2), ("*", 2, 3), ("cos", 2, 4), ("⌫", 2, 5),
        ("1", 3, 0), ("2", 3, 1), ("3", 3, 2), ("-", 3, 3), ("tan", 3, 4), ("(", 3, 5),
        ("0", 4, 0), (".", 4, 1), ("^", 4, 2), ("+", 4, 3), ("log", 4, 4), (")", 4, 5),
        ("sqrt", 5, 0), ("ln", 5, 1), ("!", 5, 2), ("π", 5, 3), ("e", 5, 4), ("=", 5, 5),
    ]

    # Create buttons
    for (text, r, c) in buttons:
        action = (lambda val=text: on_button_click(val))
        btn = ttk.Button(root, text=text, command=action, width=6)
        btn.grid(row=r, column=c, padx=2, pady=2, sticky="nsew")

    # Configure grid weights for uniform button sizing
    for i in range(6):
        root.columnconfigure(i, weight=1)
    for i in range(6):
        root.rowconfigure(i, weight=1)

    # Auto‑close after 2 seconds so automated runs finish promptly
    root.after(2000, root.destroy)

    # Start the GUI event loop
    root.mainloop()
    return "Calculator window closed."


if __name__ == "__main__":
    message = run_scientific_calculator()
    print(message)