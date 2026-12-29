import subprocess
import sys

import pytest

from n8n_agent_backtest.stats import share


def test_counts_and_value():
    result = share([(1, 2), (2, 2)])
    assert (result.count, result.total, result.executions, result.value) == (3, 4, 2, 0.75)


def test_no_interval_below_10_executions():
    assert share([(1, 1)] * 9).interval is None
    assert share([(1, 1)] * 10).interval == (1, 1)


def test_interval_of_a_known_distribution():
    # A resample has X agreeing executions of 10, X is binomial with p = 0.5.
    # P(X <= 1) = 0.011 and P(X <= 2) = 0.055, so percentile 2.5 is 2 of 10. The other is 8 of 10.
    assert share([(1, 1), (0, 1)] * 5).interval == (0.2, 0.8)


def test_steps_of_one_execution_stay_together():
    # The same distribution. With 100 single steps, the interval would be about 0.4 to 0.6.
    assert share([(10, 10), (0, 10)] * 5).interval == (0.2, 0.8)


def test_longer_executions_weigh_more():
    result = share([(9, 9)] * 5 + [(0, 1)] * 5)
    assert result.value == 0.9
    # With 2 of 10 long executions: 18 of 26. With 8: 72 of 74.
    assert result.interval == pytest.approx((18 / 26, 72 / 74))


def test_executions_without_a_case_do_not_count():
    result = share([(1, 1), (0, 1)] * 5 + [(0, 0)] * 50)
    assert (result.total, result.executions, result.interval) == (10, 10, (0.2, 0.8))
    assert share([(1, 1)] * 9 + [(0, 0)] * 5).interval is None


def test_exact_interval_of_uneven_executions():
    # Fixes the seed, the number of resamples, the percentiles and the interpolation.
    # An independent bootstrap in the review of Task 8 gave the same numbers.
    result = share((i % 7, 7 + i % 5) for i in range(23))
    assert result.interval == pytest.approx((0.218438, 0.414163), abs=1e-6)


def test_nothing_to_count():
    result = share([])
    assert (result.count, result.total, result.value, result.interval) == (0, 0, None, None)


def test_two_processes_print_the_same_interval():
    code = "from n8n_agent_backtest.stats import share; print(share((i % 3, 5) for i in range(40)))"
    runs = [subprocess.check_output([sys.executable, "-c", code]) for _ in range(2)]
    assert runs[0] == runs[1] and b"interval=(0." in runs[0]
