import ast
import math
from typing import Dict, List


def _safe_eval(node: ast.AST) -> float:
    """Recursively evaluate an AST node containing a simple arithmetic expression.

    Supported:
        - Binary operators: +, -, *, /, //, %, ** (exponent)
        - Unary operators: +, -
        - Parentheses (via nested expressions)
        - Calls to a whitelist of math functions (e.g., sqrt, sin)

    Raises:
        ValueError: If the expression contains disallowed constructs.
    """
    if isinstance(node, ast.Expression):
        return _safe_eval(node.body)

    if isinstance(node, ast.Constant):  # Python 3.8+
        if isinstance(node.value, (int, float)):
            return float(node.value)
        raise ValueError(f"Unsupported constant type: {type(node.value)}")

    if hasattr(ast, 'Num') and isinstance(node, ast.Num):  # For older Python versions
        return float(node.n)

    if isinstance(node, ast.BinOp):
        left = _safe_eval(node.left)
        right = _safe_eval(node.right)

        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            return left / right
        if isinstance(node.op, ast.FloorDiv):
            return left // right
        if isinstance(node.op, ast.Mod):
            return left % right
        if isinstance(node.op, ast.Pow):
            return left ** right
        raise ValueError(f"Unsupported binary operator: {type(node.op)}")

    if isinstance(node, ast.UnaryOp):
        operand = _safe_eval(node.operand)
        if isinstance(node.op, ast.UAdd):
            return +operand
        if isinstance(node.op, ast.USub):
            return -operand
        raise ValueError(f"Unsupported unary operator: {type(node.op)}")

    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name):
            raise ValueError("Only direct function names are allowed")
        func_name = node.func.id
        allowed_funcs = {
            "sqrt": math.sqrt,
            "sin": math.sin,
            "cos": math.cos,
            "tan": math.tan,
            "log": math.log,
            "log10": math.log10,
            "exp": math.exp,
            "abs": abs,
            "round": round,
        }
        if func_name not in allowed_funcs:
            raise ValueError(f"Function '{func_name}' is not allowed")
        if len(node.args) != 1:
            raise ValueError("Only single-argument functions are supported")
        arg = _safe_eval(node.args[0])
        return allowed_funcs[func_name](arg)

    raise ValueError(f"Unsupported expression element: {type(node)}")


def evaluate_expression(expression: str) -> float:
    """Parse and safely evaluate a simple arithmetic expression."""
    try:
        parsed = ast.parse(expression, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"Invalid syntax: {expression}") from exc
    return _safe_eval(parsed)


def compute_sample_calculations() -> Dict[str, float]:
    """Compute a set of sample arithmetic expressions using a safe evaluator.

    Returns:
        A dictionary mapping each expression (as a string) to its numeric result.
    """
    expressions: List[str] = [
        "2 + 3 * 4",          # basic precedence
        "(1 + 2) * (3 + 4)",  # parentheses
        "10 / 3",             # floating‑point division
        "2 ** 8",             # exponentiation
        "100 - 5 * 6 + 3",    # mixed operators
        "7 % 3",              # modulo
        "sqrt(16)",           # using a supported function
    ]

    results: Dict[str, float] = {}
    for expr in expressions:
        results[expr] = evaluate_expression(expr)

    return results


if __name__ == "__main__":
    calculations = compute_sample_calculations()
    for expr, value in calculations.items():
        print(f"{expr} = {value}")