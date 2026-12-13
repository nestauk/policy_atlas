"""A suite split over several machines runs every test exactly once."""

from tests.conftest import in_part


def test_every_test_runs_in_exactly_one_part() -> None:
    ids = [f"tests/area_{n % 7}/test_file_{n % 31}.py::test_case[{n}]" for n in range(500)]
    for total in (1, 2, 4):
        parts = [f"{number}/{total}" for number in range(1, total + 1)]
        assert all(sum(in_part(test_id, part) for part in parts) == 1 for test_id in ids)
        assert all(any(in_part(test_id, part) for test_id in ids) for part in parts)
