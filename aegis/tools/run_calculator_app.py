import tkinter as tk
from tkinter import ttk
from typing import Any


def run_calculator_app() -> str:
    """Launch a simple Tkinter calculator.

    The calculator provides a display entry and buttons for digits 0‑9,
    addition, subtraction, multiplication, division, clear, and equals.
    Clicking a button updates the expression shown in the display.
    Pressing ``=`` evaluates the expression using Python's ``eval`` with a
    restricted namespace; any error results in ``Error`` shown in the
    display. The function blocks until the user closes the window and
    then returns a short status message.

    Returns 'no display available' if running headless.
    """
    import os
    if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY") and os.name != "nt":
        return "no display available"

    # --- Helper functions (defined inside to keep only one top‑level function) ---
    def on_button_click(value: str) -> None:
        """Append a character to the current expression."""
        if display.get() == "Error":
            display_var.set("")
        display_var.set(display_var.get() + value)

    def on_clear() -> None:
        """Clear the display."""
        display_var.set("")

    def on_evaluate() -> None:
        """Evaluate the expression in the display safely."""
        expr = display_var.get()
        try:
            # Restrict eval to only built‑in arithmetic operators
            result = eval(expr, {"__builtins__": {}}, {})
            display_var.set(str(result))
        except Exception:
            display_var.set("Error")

    # --- Build UI ---
    root = tk.Tk()
    root.title("Simple Calculator")
    root.resizable(False, False)

    display_var = tk.StringVar()
    display = ttk.Entry(root, textvariable=display_var, font=("Arial", 20), justify="right")
    display.grid(row=0, column=0, columnspan=4, sticky="nsew", padx=5, pady=5)

    # Button layout
    btn_cfg = {"font": ("Arial", 18), "width": 4, "padding": 5}
    buttons = [
        ("7", 1, 0), ("8", 1, 1), ("9", 1, 2), ("/", 1, 3),
        ("4", 2, 0), ("5", 2, 1), ("6", 2, 2), ("*", 2, 3),
        ("1", 3, 0), ("2", 3, 1), ("3", 3, 2), ("-", 3, 3),
        ("0", 4, 0), (".", 4, 1), ("=", 4, 2), ("+", 4, 3),
    ]

    for (text, r, c) in buttons:
        if text == "=":
            cmd = on_evaluate
        elif text == "C":
            cmd = on_clear
        else:
            cmd = lambda val=text: on_button_click(val)
        ttk.Button(root, text=text, command=cmd, **btn_cfg).grid(row=r, column=c, sticky="nsew")

    # Add a clear button separately
    ttk.Button(root, text="C", command=on_clear, **btn_cfg).grid(row=5, column=0, columnspan=4, sticky="nsew", pady=(5, 0))

    # Configure grid weights for uniform button sizing
    for i in range(5):
        root.rowconfigure(i, weight=1)
    for i in range(4):
        root.columnconfigure(i, weight=1)

    # Start the GUI event loop (blocks until window is closed)
    root.mainloop()
    return "Calculator app closed."


if __name__ == "__main__":
    result = run_calculator_app()
    print(result)