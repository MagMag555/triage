"""An intentionally broken module for trying out triage right away."""


def add(a: int, b: int) -> int:
    """Adds two numbers – contains an intentional bug (a - b instead of a + b)."""
    return a - b  # TODO: should be a + b


def divide(a: int, b: int) -> float:
    """Divides a by b – raises ZeroDivisionError when b == 0."""
    return a / b
