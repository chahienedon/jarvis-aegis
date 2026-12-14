import ast
import operator
from typing import Union, Dict, List


def evaluate_expression(expression: str) -> Union[int, float]:
    """Evaluate a simple arithmetic expression safely.

    This function parses the given *expression* using the ``ast`` module and
    evaluates it while allowing only a limited set of arithmetic operations.
    Supported operators are addition (+), subtraction (-), multiplication (*),
    division (/), exponentiation (**), modulo (%), floor division (//) and
    unary plus/minus. Parentheses are also supported for grouping.

    Args:
        expression: A string containing the arithmetic expression to evaluate.
            The expression must consist of numbers (int or float) and the
            supported operators. Whitespace is ignored.

    Returns:
        The numeric result of the evaluated expression, as ``int`` when the
        result is integral, otherwise ``float``.

    Raises:
        ValueError: If the expression contains unsupported syntax or operators.
        ZeroDivisionError: If a division by zero occurs during evaluation.
    """
    # Mapping of AST operator nodes to actual Python functions
    _operators = {
        ast.Add: operator.add,
        ast.Sub: operator.sub,
        ast.Mult: operator.mul,
        ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv,
        ast.Mod: operator.mod,
        ast.Pow: operator.pow,
    }

    _unary_operators = {
        ast.UAdd: operator.pos,
        ast.USub: operator.neg,
    }

    def _eval(node: ast.AST) -> Union[int, float]:
        """Recursively evaluate an AST node."""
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
            if op_type in _operators:
                return _operators[op_type](left, right)
            raise ValueError(f"Unsupported binary operator: {op_type.__name__}")

        if isinstance(node, ast.UnaryOp):
            operand = _eval(node.operand)
            op_type = type(node.op)
            if op_type in _unary_operators:
                return _unary_operators[op_type](operand)
            raise ValueError(f"Unsupported unary operator: {op_type.__name__}")

        raise ValueError(f"Unsupported expression element: {type(node).__name__}")

    # Parse the expression into an AST node
    try:
        parsed = ast.parse(expression, mode='eval')
    except SyntaxError as exc:
        raise ValueError(f"Invalid syntax in expression: {expression}") from exc

    # Verify that the AST contains only allowed nodes
    _allowed = [ast.Expression, ast.BinOp, ast.UnaryOp, ast.Constant, ast.Load,
                ast.Add, ast.Sub, ast.Mult, ast.Div,
                ast.FloorDiv, ast.Mod, ast.Pow,
                ast.UAdd, ast.USub, ast.Expr,
                ast.Module, ast.Call, ast.Name]
    if hasattr(ast, 'Num'):
        _allowed.append(ast.Num)
    for subnode in ast.walk(parsed):
        if not isinstance(subnode, tuple(_allowed)):
            # ``ast.Call`` and ``ast.Name`` are not allowed; they appear in the
            # whitelist only to avoid false positives from the walk.
            if isinstance(subnode, (ast.Call, ast.Name)):
                raise ValueError("Function calls and variable names are not allowed.")
            raise ValueError(f"Disallowed syntax: {type(subnode).__name__}")

    result = _eval(parsed)
    # Return int when the result is mathematically integral
    if isinstance(result, float) and result.is_integer():
        return int(result)
    return result


if __name__ == "__main__":
    sample_expressions: List[str] = [
        "2 + 3 * 4",
        "(1 + 2) * (3 + 4)",
        "10 / 3",
        "2 ** 8",
        "-5 + 3",
        "7 // 2",
        "15 % 4",
        "3.5 * 2 - 1.2",
    ]

    results: Dict[str, Union[int, float]] = {}
    for expr in sample_expressions:
        results[expr] = evaluate_expression(expr)

    for expr, value in results.items():
        print(f"{expr} = {value}")