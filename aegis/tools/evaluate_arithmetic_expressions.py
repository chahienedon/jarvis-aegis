import ast
import operator
import json
from typing import Any, Dict


def evaluate_arithmetic_expressions() -> Dict[str, Any]:
    """Evaluate a set of predefined arithmetic expressions safely.

    This function demonstrates a simple calculator by parsing each expression
    with the :mod:`ast` module and evaluating it using a whitelist of allowed
    operators.  The supported operators are addition, subtraction, multiplication,
    division, exponentiation, modulo and unary plus/minus.  The function returns a
    dictionary mapping the original expression strings to their computed results.

    Returns:
        dict: Mapping of expression strings to their evaluated numeric results.
    """
    # List of expressions to evaluate – can be extended as needed.
    expressions = [
        "2 + 3 * 4",
        "(10 - 2) / 4",
        "5 ** 3",
        "7 % 3",
        "-8 + 2 * (3 + 1)",
        "100 / (5 * 2)",
        "3.5 * 2.0 + 1.5",
    ]

    # Mapping of AST operator nodes to actual Python functions.
    operators = {
        ast.Add: operator.add,
        ast.Sub: operator.sub,
        ast.Mult: operator.mul,
        ast.Div: operator.truediv,
        ast.Pow: operator.pow,
        ast.Mod: operator.mod,
        ast.UAdd: operator.pos,
        ast.USub: operator.neg,
    }

    def _eval(node: ast.AST) -> Any:
        """Recursively evaluate an AST node using the allowed operators."""
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if hasattr(ast, 'Num') and isinstance(node, ast.Num):  # For Python <3.12
            return node.n
        if isinstance(node, ast.Constant):  # For Python >=3.8
            if isinstance(node.value, (int, float)):
                return node.value
            raise ValueError(f"Unsupported constant type: {type(node.value)}")
        if isinstance(node, ast.BinOp):
            left = _eval(node.left)
            right = _eval(node.right)
            op_type = type(node.op)
            if op_type in operators:
                return operators[op_type](left, right)
            raise ValueError(f"Unsupported binary operator: {op_type}")
        if isinstance(node, ast.UnaryOp):
            operand = _eval(node.operand)
            op_type = type(node.op)
            if op_type in operators:
                return operators[op_type](operand)
            raise ValueError(f"Unsupported unary operator: {op_type}")
        raise ValueError(f"Unsupported expression node: {type(node)}")

    results = {}
    for expr in expressions:
        # Parse the expression into an AST safely.
        parsed = ast.parse(expr, mode='eval')
        # Evaluate using the whitelist.
        results[expr] = _eval(parsed)

    return results


if __name__ == "__main__":
    calculation_results = evaluate_arithmetic_expressions()
    print(json.dumps(calculation_results, indent=2, ensure_ascii=False))