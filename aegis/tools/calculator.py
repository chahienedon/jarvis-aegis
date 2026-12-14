"""Aegis Calculator — Full-featured scientific calculator with GUI.

Features:
- Basic arithmetic: +, -, *, /
- Scientific: sin, cos, tan, log, ln, sqrt, pow, factorial
- Constants: pi, e
- History panel with last 50 calculations
- Keyboard shortcuts
- Dark/Light theme toggle
- Parentheses nesting support
- Error handling with user-friendly messages
- Copy result to clipboard
"""
import tkinter as tk
from tkinter import messagebox
import math
import json
import os
from datetime import datetime
from typing import Optional


THEMES = {
    "dark": {
        "bg": "#1a1b26", "display": "#16161e", "result_fg": "#c0caf5",
        "expr_fg": "#565f89", "num_bg": "#24283b", "num_fg": "#c0caf5",
        "op_bg": "#24283b", "op_fg": "#bb9af7", "func_bg": "#24283b",
        "func_fg": "#f7768e", "eq_bg": "#9ece6a", "eq_fg": "#1a1b26",
        "hist_bg": "#16161e", "hist_fg": "#a9b1d6", "hist_sel": "#343b58",
        "border": "#3b4261",
    },
    "light": {
        "bg": "#f5f5f5", "display": "#ffffff", "result_fg": "#1a1b26",
        "expr_fg": "#787c99", "num_bg": "#e8e8e8", "num_fg": "#1a1b26",
        "op_bg": "#e0daf0", "op_fg": "#7c3aed", "func_bg": "#fde8e8",
        "func_fg": "#dc2626", "eq_bg": "#22c55e", "eq_fg": "#ffffff",
        "hist_bg": "#ffffff", "hist_fg": "#374151", "hist_sel": "#e5e7eb",
        "border": "#d1d5db",
    },
}


class CalcHistory:
    def __init__(self, max_items: int = 50):
        self.max_items = max_items
        self.items: list[dict] = []
        self.path = os.path.join(os.path.dirname(__file__), "..", "memory", "calc_history.json")
        self._load()

    def _load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                self.items = json.load(f)[:self.max_items]
        except (FileNotFoundError, json.JSONDecodeError):
            self.items = []

    def _save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(self.items[:self.max_items], f, ensure_ascii=False, indent=2)

    def add(self, expression: str, result: str):
        self.items.insert(0, {
            "expression": expression,
            "result": result,
            "timestamp": datetime.now().isoformat(),
        })
        self.items = self.items[:self.max_items]
        self._save()

    def clear(self):
        self.items.clear()
        self._save()


class SafeEvaluator:
    ALLOWED_NAMES = {
        "pi": math.pi, "e": math.e, "tau": math.tau,
        "abs": abs, "round": round, "int": int, "float": float,
        "sin": math.sin, "cos": math.cos, "tan": math.tan,
        "asin": math.asin, "acos": math.acos, "atan": math.atan,
        "sinh": math.sinh, "cosh": math.cosh, "tanh": math.tanh,
        "log": math.log, "log10": math.log10, "log2": math.log2,
        "ln": math.ln if hasattr(math, "ln") else math.log,
        "sqrt": math.sqrt, "cbrt": lambda x: x ** (1/3),
        "pow": pow, "exp": math.exp,
        "factorial": math.factorial, "gcd": math.gcd,
        "ceil": math.ceil, "floor": math.floor,
        "hypot": math.hypot, "degrees": math.degrees, "radians": math.radians,
    }

    @staticmethod
    def evaluate(expr: str) -> str:
        expr = expr.strip()
        if not expr:
            raise ValueError("Empty expression")
        try:
            code = compile(expr, "<calc>", "eval")
            for name in code.co_names:
                if name not in SafeEvaluator.ALLOWED_NAMES:
                    raise ValueError(f"Unknown function: {name}")
            result = eval(code, {"__builtins__": {}}, SafeEvaluator.ALLOWED_NAMES)
            if isinstance(result, float):
                if result == int(result) and abs(result) < 1e15:
                    result = int(result)
                elif abs(result) > 1e15 or (abs(result) < 1e-10 and result != 0):
                    result = f"{result:.6e}"
                else:
                    result = round(result, 10)
            return str(result)
        except ZeroDivisionError:
            raise ValueError("Division by zero")
        except OverflowError:
            raise ValueError("Result too large")
        except Exception as e:
            raise ValueError(str(e))


class Calculator:
    def __init__(self):
        try:
            self.root = tk.Tk()
        except tk.TclError:
            raise RuntimeError("GUI not available (headless environment).")
        self.root.title("Aegis Calculator")
        self.root.geometry("380x620")
        self.root.minsize(380, 620)
        self.root.configure(bg=THEMES["dark"]["bg"])

        self.theme_name = "dark"
        self.theme = THEMES["dark"]
        self.expression = ""
        self.result_var = tk.StringVar(value="0")
        self.history = CalcHistory()
        self.evaluator = SafeEvaluator()
        self._history_visible = False

        self._build_ui()
        self.root.bind("<Key>", self._on_key)
        self.root.bind("<Control-z>", lambda e: self._undo())

    def _build_ui(self):
        top_bar = tk.Frame(self.root, bg=self.theme["bg"])
        top_bar.pack(fill="x", padx=10, pady=(8, 0))

        theme_btn = tk.Button(
            top_bar, text="Theme", font=("Consolas", 9),
            bg=self.theme["func_bg"], fg=self.theme["func_fg"],
            relief="flat", bd=0, cursor="hand2", command=self._toggle_theme
        )
        theme_btn.pack(side="left")

        hist_btn = tk.Button(
            top_bar, text="History", font=("Consolas", 9),
            bg=self.theme["func_bg"], fg=self.theme["func_fg"],
            relief="flat", bd=0, cursor="hand2", command=self._toggle_history
        )
        hist_btn.pack(side="left", padx=(6, 0))

        clear_hist_btn = tk.Button(
            top_bar, text="Clear Hist", font=("Consolas", 9),
            bg=self.theme["func_bg"], fg=self.theme["func_fg"],
            relief="flat", bd=0, cursor="hand2", command=self._clear_history
        )
        clear_hist_btn.pack(side="left", padx=(6, 0))

        copy_btn = tk.Button(
            top_bar, text="Copy", font=("Consolas", 9),
            bg=self.theme["func_bg"], fg=self.theme["func_fg"],
            relief="flat", bd=0, cursor="hand2", command=self._copy_result
        )
        copy_btn.pack(side="right")

        display_frame = tk.Frame(self.root, bg=self.theme["display"], height=100)
        display_frame.pack(fill="x", padx=10, pady=(8, 0))
        display_frame.pack_propagate(False)

        self.expr_label = tk.Label(
            display_frame, text="", font=("Consolas", 13),
            bg=self.theme["display"], fg=self.theme["expr_fg"], anchor="e"
        )
        self.expr_label.pack(fill="x", padx=10, pady=(10, 0))

        result_label = tk.Label(
            display_frame, textvariable=self.result_var,
            font=("Consolas", 30, "bold"), bg=self.theme["display"],
            fg=self.theme["result_fg"], anchor="e"
        )
        result_label.pack(fill="x", padx=10, pady=(0, 10))

        self.history_frame = tk.Frame(self.root, bg=self.theme["hist_bg"], height=0)
        self.history_listbox = tk.Listbox(
            self.history_frame, font=("Consolas", 10),
            bg=self.theme["hist_bg"], fg=self.theme["hist_fg"],
            selectbackground=self.theme["hist_sel"], selectforeground=self.theme["result_fg"],
            relief="flat", bd=0, highlightthickness=0
        )
        self.history_listbox.pack(fill="both", expand=True, padx=6, pady=6)
        self.history_listbox.bind("<Double-1>", self._on_history_select)
        self._refresh_history_list()

        buttons = [
            ["sin", "cos", "tan", "pi", "C"],
            ["log", "ln", "sqrt", "(", ")"],
            ["7", "8", "9", "/", "BS"],
            ["4", "5", "6", "*", "^"],
            ["1", "2", "3", "-", "!"],
            ["0", ".", "e", "+", "="],
        ]

        btn_frame = tk.Frame(self.root, bg=self.theme["bg"])
        btn_frame.pack(fill="both", expand=True, padx=10, pady=(8, 10))

        for r, row in enumerate(buttons):
            btn_frame.rowconfigure(r, weight=1)
            for c, ch in enumerate(row):
                btn_frame.columnconfigure(c, weight=1)
                if ch in "/*-+^":
                    bg, fg = self.theme["op_bg"], self.theme["op_fg"]
                elif ch in ("C", "(", ")", "BS"):
                    bg, fg = self.theme["func_bg"], self.theme["func_fg"]
                elif ch == "=":
                    bg, fg = self.theme["eq_bg"], self.theme["eq_fg"]
                elif ch in ("sin", "cos", "tan", "log", "ln", "sqrt", "pi", "e", "!"):
                    bg, fg = self.theme["func_bg"], self.theme["func_fg"]
                else:
                    bg, fg = self.theme["num_bg"], self.theme["num_fg"]

                btn = tk.Button(
                    btn_frame, text=ch, font=("Consolas", 14, "bold"),
                    bg=bg, fg=fg, activebackground=self.theme["hist_sel"],
                    relief="flat", bd=0, cursor="hand2",
                    command=lambda x=ch: self._on_button(x)
                )
                btn.grid(row=r, column=c, sticky="nsew", padx=2, pady=2)

    def _on_button(self, char: str):
        if char == "C":
            self.expression = ""
            self.result_var.set("0")
            self.expr_label.config(text="")
            return
        if char == "BS":
            self.expression = self.expression[:-1]
            self.result_var.set(self.expression or "0")
            self.expr_label.config(text=self.expression)
            return
        if char == "=":
            self._calculate()
            return
        if char == "^":
            self.expression += "**"
            self.result_var.set(self.expression)
            self.expr_label.config(text=self.expression)
            return
        if char == "!":
            self.expression += "factorial("
            self.result_var.set(self.expression)
            self.expr_label.config(text=self.expression)
            return
        if char in ("sin", "cos", "tan", "log", "ln", "sqrt"):
            self.expression += f"{char}("
            self.result_var.set(self.expression)
            self.expr_label.config(text=self.expression)
            return
        if char in ("pi", "e"):
            self.expression += char
            self.result_var.set(self.expression)
            self.expr_label.config(text=self.expression)
            return
        self.expression += char
        self.result_var.set(self.expression)
        self.expr_label.config(text=self.expression)

    def _calculate(self):
        expr = self.expression
        if not expr:
            return
        try:
            result = self.evaluator.evaluate(expr)
            self.history.add(expr, result)
            self._refresh_history_list()
            self.expr_label.config(text=f"{expr} =")
            self.result_var.set(result)
            self.expression = result
        except ValueError as e:
            self.result_var.set(f"Error: {e}")
            self.expression = ""

    def _on_key(self, event):
        key = event.char
        if key in "0123456789":
            self._on_button(key)
        elif key in "+-*/().":
            self._on_button(key)
        elif key == "\r":
            self._on_button("=")
        elif key == "\x08":
            self._on_button("BS")
        elif key == "\x1b":
            self._on_button("C")
        elif key == "^":
            self._on_button("^")

    def _toggle_theme(self):
        self.theme_name = "light" if self.theme_name == "dark" else "dark"
        self.theme = THEMES[self.theme_name]
        self.root.configure(bg=self.theme["bg"])
        self.root.update()
        self.root.after(10, self._rebuild_ui)

    def _rebuild_ui(self):
        for widget in self.root.winfo_children():
            widget.destroy()
        self._build_ui()

    def _toggle_history(self):
        if self._history_visible:
            self.history_frame.pack_forget()
            self._history_visible = False
            self.root.geometry("380x620")
        else:
            self.history_frame.pack(fill="both", expand=True, padx=10, after=self.root.winfo_children()[1])
            self._history_visible = True
            self.root.geometry("380x780")

    def _refresh_history_list(self):
        self.history_listbox.delete(0, tk.END)
        for item in self.history.items[:30]:
            self.history_listbox.insert(tk.END, f"{item['expression']} = {item['result']}")

    def _on_history_select(self, event):
        sel = self.history_listbox.curselection()
        if sel:
            text = self.history_listbox.get(sel[0])
            parts = text.rsplit(" = ", 1)
            if len(parts) == 2:
                self.expression = parts[1]
                self.result_var.set(self.expression)
                self.expr_label.config(text=f"{parts[0]} =")

    def _clear_history(self):
        self.history.clear()
        self._refresh_history_list()

    def _copy_result(self):
        result = self.result_var.get()
        if result and result != "0" and not result.startswith("Error"):
            self.root.clipboard_clear()
            self.root.clipboard_append(result)

    def _undo(self):
        if self.expression:
            self.expression = self.expression[:-1]
            self.result_var.set(self.expression or "0")
            self.expr_label.config(text=self.expression)

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    Calculator().run()
