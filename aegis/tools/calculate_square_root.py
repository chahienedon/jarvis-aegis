import math

def calculate_square_root(number: float) -> float:
    """Calculate the square root of a given non‑negative number.

    Args:
        number: A non‑negative real number.

    Returns:
        The square root of *number*.

    Raises:
        ValueError: If *number* is negative.
    """
    if number < 0:
        raise ValueError("Cannot compute square root of a negative number.")
    return math.sqrt(number)


if __name__ == "__main__":
    sample_number = 25.0
    sqrt_result = calculate_square_root(sample_number)
    print(f"The square root of {sample_number} is {sqrt_result}")