from solution import calculate_average


def test_zero_count_does_not_raise() -> None:
    calculate_average(10, 0)


def test_positive_count_returns_correct_average() -> None:
    assert calculate_average(10, 2) == 5
