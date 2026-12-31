"""A failing test for trying out triage locally right away."""

from demo_app.calculator import add


def test_add_returns_sum() -> None:
    """add(2, 3) should return 5, but returns 1 (broken function)."""
    assert add(2, 3) == 5
