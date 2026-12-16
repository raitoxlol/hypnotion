import threading
import time

from conftest import hypnotion as pkg


class Quiet:
    def poll_once(self):
        pass


def test_reload_leaves_exactly_one_poller_even_with_old_style_ones_running(monkeypatch, tmp_path):
    def old_start_poller():
        stop = threading.Event()

        def loop():
            while not stop.wait(0.02):
                pass
        threading.Thread(target=loop, name=pkg.POLLER_NAME, daemon=True).start()
        return stop

    olds = [old_start_poller() for _ in range(3)]
    monkeypatch.setattr(pkg, "POLL_S", 0.02)
    pkg._start_poller(Quiet(), tmp_path / "poller.lock")
    pkg._start_poller(Quiet(), tmp_path / "poller.lock")
    time.sleep(0.2)
    assert all(s.is_set() for s in olds)
    alive = [t for t in threading.enumerate() if t.name == pkg.POLLER_NAME and t.is_alive()]
    assert len(alive) == 1
    pkg._stop_running_pollers()


def test_only_one_process_lock_holder(tmp_path):
    a = pkg._ProcessLock(tmp_path / "poller.lock")
    b = pkg._ProcessLock(tmp_path / "poller.lock")
    assert a.held() and not b.held()


def test_agent_workers_do_not_poll(monkeypatch, tmp_path):
    pkg._stop_running_pollers()
    time.sleep(0.05)
    monkeypatch.setattr(pkg.sys, "argv", ["/x/agent/managed_worker.py"])
    pkg._start_poller(Quiet(), tmp_path / "poller.lock")
    assert not [t for t in threading.enumerate() if t.name == pkg.POLLER_NAME and t.is_alive()]


def test_a_reloaded_module_reuses_the_lock_its_process_holds(tmp_path):
    path = tmp_path / "poller.lock"
    assert pkg._LOCKS.setdefault(str(path), pkg._ProcessLock(path)).held()
    pkg.__spec__.loader.exec_module(pkg)
    assert pkg._LOCKS.setdefault(str(path), pkg._ProcessLock(path)).held()


def test_only_the_gateway_takes_the_lock_and_polls(monkeypatch, tmp_path):
    """Live bug: `hermes serve` loaded the profile plugins, took the lock first, and could not deliver."""
    pkg._stop_running_pollers()
    time.sleep(0.05)
    polls, ticks = [], []

    class Schedules:
        def tick(self, stopped):
            ticks.append(stopped)

    class Counting:
        crons = Schedules()

        def poll_once(self):
            polls.append(1)

    kind = {"v": "serve"}
    monkeypatch.setattr(pkg, "_is_gateway", lambda: kind["v"] == "gateway")
    monkeypatch.setattr(pkg, "POLL_S", 0.02)
    path = tmp_path / "poller.lock"
    assert pkg._LOCKS.setdefault(str(path), pkg._ProcessLock(path)).held()  # taken by an older build
    pkg._start_poller(Counting(), path)
    time.sleep(0.15)
    assert not polls and not ticks
    assert pkg._ProcessLock(path).held()  # a non-gateway process left the lock free
    pkg._stop_running_pollers()
    time.sleep(0.05)
    path2 = tmp_path / "poller2.lock"
    kind["v"] = "gateway"
    pkg._start_poller(Counting(), path2)
    time.sleep(0.15)
    assert polls and ticks and not ticks[0]()
    pkg._stop_running_pollers()
    assert ticks[0]()


def test_is_gateway_reads_the_hermes_process_kind(monkeypatch):
    import types, sys as _sys
    mod = types.ModuleType("hermes_cli.observability.shared_metrics_process")
    for name in ("hermes_cli", "hermes_cli.observability"):
        monkeypatch.setitem(_sys.modules, name, _sys.modules.get(name) or types.ModuleType(name))
    monkeypatch.setitem(_sys.modules, mod.__name__, mod)
    mod.current_process_kind = lambda: "serve"
    assert not pkg._is_gateway()
    mod.current_process_kind = lambda: "gateway"
    assert pkg._is_gateway()


def test_legacy_poller_is_stopped_only_for_the_same_profile(tmp_path):
    stop = threading.Event()
    old = threading.Thread(target=stop.wait, name="resident-t3-poller", daemon=True)
    old.resident_stop = stop
    old.resident_lock_path = tmp_path / "resident/poller.lock"
    old.start()
    try:
        pkg._stop_running_pollers(tmp_path / "another/poller.lock")
        assert not stop.is_set()
        pkg._stop_running_pollers(old.resident_lock_path)
        assert stop.is_set()
    finally:
        stop.set()
        old.join(2)
