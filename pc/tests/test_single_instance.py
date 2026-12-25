import threading
import time

from phonebridge import single_instance as si


class FakeWindow:
    def __init__(self, responds):
        self.responds, self.shown = responds, 0

    def request_show(self):
        e = threading.Event(); self.shown += 1
        if self.responds:
            e.set()
        return e


def _server(window, ready=True):
    guard = si.try_bind(0)
    l = si.Listener(guard, ready_wait=0.3, show_wait=0.3)
    if ready:
        l.set_window(window)
    return guard, guard.getsockname()[1]


def test_working_copy_confirms():
    w = FakeWindow(True); g, port = _server(w)
    assert si.ask_to_show(port, timeout=2) and w.shown == 1
    assert si.try_bind(port) is None  # still the only instance
    g.close()


def test_stuck_window_is_reported():
    g, port = _server(FakeWindow(False))
    assert not si.ask_to_show(port, timeout=2)
    g.close()


def test_never_ready_and_nobody_listening():
    g, port = _server(FakeWindow(True), ready=False)
    assert not si.ask_to_show(port, timeout=2)
    g.close()
    assert not si.ask_to_show(port, timeout=1)


def test_frozen_process_is_detected_fast():
    guard = si.try_bind(0)  # the OS accepts the connection, but nobody ever answers
    t = time.monotonic()
    assert not si.ask_to_show(guard.getsockname()[1])
    assert time.monotonic() - t < si.HI_WAIT + 1
    guard.close()


def test_repeated_clicks_replace_only_once(monkeypatch):
    stuck = si.try_bind(0); port = stuck.getsockname()[1]
    replaced, w, results = [], FakeWindow(True), []

    def fake_replace(p):
        replaced.append(p); time.sleep(0.5); stuck.close()
        g = si.try_bind(p); si.Listener(g).set_window(w)
        return g
    monkeypatch.setattr(si, "replace_stuck", fake_replace)
    ts = [threading.Thread(target=lambda: results.append(si.take_over(port))) for _ in range(3)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert len(replaced) == 1
    assert sorted(shown for _g, shown in results) == [False, True, True]
    next(g for g, _s in results if g).close()
