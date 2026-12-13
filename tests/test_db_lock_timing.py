"""V7 G4: the database lock reports slow holders (measure before fixing) and still behaves like an RLock."""
import threading
import time

from lucy.server.timed_lock import TimedRLock


def test_reentrant_and_only_the_outer_hold_is_timed():
    lk = TimedRLock("t", warn_ms=10_000)
    with lk:
        with lk:
            pass
    assert lk.holds == 1 and lk.slow == 0


def test_a_slow_holder_is_reported_with_its_place():
    lk = TimedRLock("t", warn_ms=20)

    def slow_writer():
        with lk:
            time.sleep(0.05)
    slow_writer()
    s = lk.stats()
    assert s["slow"] == 1 and s["max_ms"] >= 40 and "slow_writer" in s["max_where"]


def test_other_threads_wait_like_with_a_real_lock():
    lk = TimedRLock("t", warn_ms=10_000)
    order = []

    def a():
        with lk:
            order.append("a-in")
            time.sleep(0.05)
            order.append("a-out")

    def b():
        time.sleep(0.01)
        with lk:
            order.append("b")
    ta, tb = threading.Thread(target=a), threading.Thread(target=b)
    ta.start(); tb.start(); ta.join(); tb.join()
    assert order == ["a-in", "a-out", "b"]
