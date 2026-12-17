"""Offline local setup: only explicit consent can reach a runner."""

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

MODULE = Path(__file__).resolve().parents[1] / "clients/python/slate_connect.py"


def load():
    spec = importlib.util.spec_from_file_location("slate_connect", MODULE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def connect():
    return load()


def fake_server(request):
    path = request.url.path
    if path == "/healthz":
        return httpx.Response(200, json={"version": "test", "min_runner_protocol": 2})
    if path.endswith("/exchange"):
        assert request.method == "POST"
        assert "code" in json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "token": "LOCAL-TEST-SECRET",
                "account_handle": "robot",
                "server_protocol": 2,
                "connection": {
                    "id": "aBcDeF123456",
                    "account_id": "agent",
                    "list_ids": ["list-a"],
                    "state": "connected",
                },
            },
        )
    if path.endswith("/me"):
        return httpx.Response(
            200,
            json={
                "account": {"id": "agent", "handle": "robot", "kind": "agent"},
                "scopes": ["write"],
                "access": {"lists": {"list-a": "edit"}},
            },
        )
    if path.endswith("/lists"):
        return httpx.Response(200, json=[{"id": "list-a"}])
    if path.endswith("/agent-connections"):
        return httpx.Response(
            200,
            json={
                "connections": [
                    {
                        "id": "aBcDeF123456",
                        "state": "connected",
                        "account_id": "agent",
                        "list_ids": ["list-a"],
                        "capabilities": ["task"],
                    }
                ]
            },
        )
    if path.endswith("/heartbeat"):
        return httpx.Response(200, json={"state": "connected"})
    if request.method == "DELETE":
        return httpx.Response(204)
    raise AssertionError(str(request.url))


def options(tmp_path):
    return dict(
        url="http://127.0.0.1:8765",
        code="ONE-USE-CODE",
        name="robot",
        root=tmp_path / "connections",
        adapter="custom",
        command=f'"{sys.executable}" -V',
        cwd=tmp_path,
        device_name="test",
        profile=None,
        endpoint=None,
        runtime_key_env=None,
    )


def test_url_validation_and_no_argv_code(connect, capsys):
    for bad in (
        "http://example.com",
        "https://user:secret@example.com",
        "https://example.com/path",
        "https://example.com?token=secret",
        "https://example.com#code",
        "file:///tmp",
    ):
        with pytest.raises(connect.SetupError):
            connect.origin(bad)
    assert connect.origin("http://127.0.0.1:8/") == "http://127.0.0.1:8"
    assert connect.origin("https://example.com") == "https://example.com"
    with pytest.raises(SystemExit):
        connect.parser().parse_args(["connect", "--url", "https://example.com", "--code", "secret"])
    assert "secret" not in capsys.readouterr().err


def test_connect_owner_only_no_overwrite_no_profile_changes(connect, tmp_path):
    calls = []

    def server(r):
        calls.append(r)
        return fake_server(r)

    with httpx.Client(transport=httpx.MockTransport(server)) as client:
        config = connect.connect_local(client=client, **options(tmp_path))
        directory = tmp_path / "connections/robot"
        connect.check_private(directory)
        connect.check_private(directory / "credentials.json")
        saved = json.loads((directory / "config.json").read_text())
        assert "LOCAL-TEST-SECRET" not in json.dumps(saved)
        assert "ONE-USE-CODE" not in "".join(
            f.read_text() for f in directory.iterdir() if f.is_file()
        )
        assert config["connection_id"] == "aBcDeF123456"
        before = len(calls)
        with pytest.raises(connect.SetupError):
            connect.connect_local(client=client, **options(tmp_path))
        assert len(calls) == before
        assert sorted(p.name for p in tmp_path.iterdir()) == ["connections"]


def test_network_and_local_failures_do_not_exchange(connect, tmp_path):
    called = []

    def server(r):
        called.append(r.method)
        return httpx.Response(503, json={"detail": "LOCAL-TEST-SECRET"})

    with httpx.Client(transport=httpx.MockTransport(server)) as client:
        with pytest.raises(connect.SetupError) as error:
            connect.connect_local(client=client, **options(tmp_path))
        assert "SECRET" not in str(error.value)
        assert not (tmp_path / "connections/robot").exists()
        bad = options(tmp_path) | {"cwd": tmp_path / "missing"}
        before = len(called)
        with pytest.raises(connect.SetupError):
            connect.connect_local(client=client, **bad)
        assert len(called) == before


def test_doctor_read_only_and_test_does_not_claim_ready(connect, tmp_path):
    calls = []

    def server(r):
        calls.append(r)
        return fake_server(r)

    with httpx.Client(transport=httpx.MockTransport(server)) as client:
        connect.connect_local(client=client, **options(tmp_path))
        directory = tmp_path / "connections/robot"
        before = {p.name: p.read_bytes() for p in directory.iterdir()}
        calls.clear()
        result = connect.doctor(directory, client=client)
        assert result["state"] == "connected"
        assert "not run" in result["detail"]
        assert all(r.method == "GET" for r in calls)
        assert {p.name: p.read_bytes() for p in directory.iterdir()} == before
        calls.clear()
        result = connect.doctor(directory, client=client, test=True)
        assert result["state"] == "needs_setup"
        assert all(r.method == "GET" for r in calls)


def test_runtime_missing_and_wrong_identity_never_launch(connect, tmp_path):
    with httpx.Client(transport=httpx.MockTransport(fake_server)) as client:
        connect.connect_local(client=client, **options(tmp_path))
        directory = tmp_path / "connections/robot"
        cfg = json.loads((directory / "config.json").read_text())
        cfg["command"] = "nonexistent-executable-for-test"
        (directory / "config.json").write_text(json.dumps(cfg))
        assert connect.doctor(directory, client=client)["state"] == "runtime_unavailable"
        with pytest.raises(connect.SetupError):
            connect.run_local(directory, client=client, once=True)


def test_disconnect_readback_before_remove(connect, tmp_path):
    revoked = False

    def server(r):
        nonlocal revoked
        if r.method == "DELETE":
            revoked = True
            return httpx.Response(204)
        if revoked and r.url.path.endswith("/me"):
            return httpx.Response(401)
        return fake_server(r)

    with httpx.Client(transport=httpx.MockTransport(server)) as client:
        connect.connect_local(client=client, **options(tmp_path))
        directory = tmp_path / "connections/robot"
        connect.disconnect(directory, client=client)
        assert not (directory / "credentials.json").exists()
        assert (directory / "config.json").exists()
        assert connect.local_list(tmp_path / "connections")[0]["state"] == "disconnected"


def test_reject_symlink_storage(connect, tmp_path):
    if os.name == "nt":
        pytest.skip("Windows unprivileged symlink creation depends on developer mode")
    real = tmp_path / "real"
    real.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(real, target_is_directory=True)
    with pytest.raises(connect.SetupError):
        connect.connect_local(client=None, **(options(tmp_path) | {"root": alias}))


def test_real_runner_claims_dummy_exec_and_finishes(
    connect, tmp_path, client, alex, todo, make_account
):
    agent, _ = make_account()
    paired = client.post(
        "/api/v1/agent-connections/pairings",
        headers=alex,
        json={"account_id": agent["id"], "label": "Isolated test", "list_ids": [todo["id"]]},
    ).json()
    dummy = tmp_path / "dummy.py"
    dummy.write_text(
        "import json, sys\ntask = json.load(sys.stdin)\n"
        'print(json.dumps({"outcome": "done", "note": "Dummy completed"}))\n'
    )
    opt = options(tmp_path) | {"code": paired["code"], "command": f'"{sys.executable}" "{dummy}"'}
    connect.connect_local(client=client, **opt)
    item = client.post(
        "/api/v1/items",
        headers=alex,
        json={"list_id": todo["id"], "title": "Local dummy only", "assignees": [agent["handle"]]},
    ).json()
    assert connect.run_local(tmp_path / "connections/robot", client=client, once=True) == 0
    view = client.get("/api/v1/items/" + item["id"], headers=alex).json()
    assert view["status"]["kind"] == "done"
    assert connect.run_local(tmp_path / "connections/robot", client=client, once=True) == 2


def test_resident_path_calls_supported_runner_method(connect, tmp_path, monkeypatch):
    from types import SimpleNamespace

    calls = []

    class DummyRunner:
        def __init__(self, *args, **kwargs):
            pass

        def forever(self):
            calls.append("forever")

        def stop(self):
            calls.append("stop")

    module = SimpleNamespace(Runner=DummyRunner, RUNNER_PROTOCOL=2, SlateHTTPError=RuntimeError)
    monkeypatch.setattr(connect, "_runner_module", lambda: module)
    with httpx.Client(transport=httpx.MockTransport(fake_server)) as client:
        connect.connect_local(client=client, **options(tmp_path))
        assert connect.run_local(tmp_path / "connections/robot", client=client) == 0
    assert calls == ["forever", "stop"]


def test_signal_does_not_wait_for_own_active_run(connect, tmp_path, monkeypatch):
    import signal
    import threading
    from types import SimpleNamespace

    stopped = threading.Event()
    main_thread = threading.get_ident()

    class DummyRunner:
        def __init__(self, *args, **kwargs):
            pass

        def forever(self):
            signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
            assert stopped.wait(2)

        def stop(self):
            assert threading.get_ident() != main_thread
            stopped.set()

    module = SimpleNamespace(Runner=DummyRunner, RUNNER_PROTOCOL=2, SlateHTTPError=RuntimeError)
    monkeypatch.setattr(connect, "_runner_module", lambda: module)
    with httpx.Client(transport=httpx.MockTransport(fake_server)) as client:
        connect.connect_local(client=client, **options(tmp_path))
        connect.run_local(tmp_path / "connections/robot", client=client)


def test_heartbeat_failure_stops_resident_without_secret_logs(connect, tmp_path, monkeypatch):
    import threading
    from types import SimpleNamespace

    stopped = threading.Event()
    beats = []

    class DummyRunner:
        def __init__(self, *args, **kwargs):
            pass

        def forever(self):
            assert stopped.wait(2)

        def stop(self):
            stopped.set()

    module = SimpleNamespace(Runner=DummyRunner, RUNNER_PROTOCOL=2, SlateHTTPError=RuntimeError)
    monkeypatch.setattr(connect, "_runner_module", lambda: module)
    monkeypatch.setattr(connect, "HEARTBEAT_SECONDS", 0.01)

    def server(r):
        if r.url.path.endswith("/heartbeat"):
            beats.append(r)
            if len(beats) > 1:
                return httpx.Response(401, json={"detail": "LOCAL-TEST-SECRET"})
        return fake_server(r)

    with httpx.Client(transport=httpx.MockTransport(server)) as client:
        connect.connect_local(client=client, **options(tmp_path))
        with pytest.raises(connect.SetupError, match="heartbeat failed") as error:
            connect.run_local(tmp_path / "connections/robot", client=client)
        assert "SECRET" not in str(error.value)
        assert len(beats) == 2


def test_request_classifies_transient_and_permanent_errors(connect):
    def make_client(handler):
        return httpx.Client(transport=httpx.MockTransport(handler))

    for exc in (httpx.ReadTimeout("LOCAL-TEST-SECRET"), httpx.ConnectError("LOCAL-TEST-SECRET")):
        with make_client(lambda r, exc=exc: (_ for _ in ()).throw(exc)) as client:
            with pytest.raises(connect.SetupError) as error:
                connect._request(client, "POST", "http://127.0.0.1:8765/heartbeat")
            assert error.value.transient is True
            assert error.value.status_code is None
            assert "SECRET" not in str(error.value)

    for status in (429, 500, 502, 503):
        with make_client(
            lambda r, status=status: httpx.Response(status, json={"detail": "LOCAL-TEST-SECRET"})
        ) as client:
            with pytest.raises(connect.SetupError) as error:
                connect._request(client, "POST", "http://127.0.0.1:8765/heartbeat")
            assert error.value.transient is True
            assert error.value.status_code == status
            assert "SECRET" not in str(error.value)

    for status in (302, 400, 401, 403, 404, 410, 422, 426):
        with make_client(
            lambda r, status=status: httpx.Response(status, json={"detail": "LOCAL-TEST-SECRET"})
        ) as client:
            with pytest.raises(connect.SetupError) as error:
                connect._request(client, "POST", "http://127.0.0.1:8765/heartbeat")
            assert error.value.transient is False
            assert error.value.status_code == status
            assert "SECRET" not in str(error.value)

    with make_client(lambda r: httpx.Response(200, content=b"not-json")) as client:
        with pytest.raises(connect.SetupError) as error:
            connect._request(client, "POST", "http://127.0.0.1:8765/heartbeat")
        assert error.value.transient is False
        assert error.value.status_code is None


@pytest.mark.parametrize(
    "failure",
    [
        httpx.ReadTimeout("LOCAL-TEST-SECRET"),
        httpx.ConnectError("LOCAL-TEST-SECRET"),
        429,
        500,
        502,
        503,
    ],
)
def test_heartbeat_retries_transient_errors_and_recovers(
    connect, tmp_path, monkeypatch, capsys, failure
):
    import threading

    stopped = threading.Event()
    recovered = threading.Event()
    beats = []

    class DummyRunner:
        def __init__(self, *args, **kwargs):
            pass

        def forever(self):
            assert recovered.wait(2)
            assert not stopped.is_set()

        def stop(self):
            stopped.set()

    module = SimpleNamespace(Runner=DummyRunner, RUNNER_PROTOCOL=2, SlateHTTPError=RuntimeError)
    monkeypatch.setattr(connect, "_runner_module", lambda: module)
    monkeypatch.setattr(connect, "HEARTBEAT_SECONDS", 0.01)

    def server(r):
        if r.url.path.endswith("/heartbeat"):
            beats.append(r)
            if len(beats) in (2, 3):
                if isinstance(failure, Exception):
                    raise failure
                return httpx.Response(failure, json={"detail": "LOCAL-TEST-SECRET"})
            if len(beats) == 4:
                recovered.set()
            return httpx.Response(200, json={"state": "connected"})
        return fake_server(r)

    with httpx.Client(transport=httpx.MockTransport(server)) as client:
        connect.connect_local(client=client, **options(tmp_path))
        assert connect.run_local(tmp_path / "connections/robot", client=client) == 0
    captured = capsys.readouterr()
    assert "SECRET" not in captured.out
    assert "SECRET" not in captured.err
    assert len(beats) >= 4


def test_heartbeat_backoff_doubles_caps_and_resets(connect, tmp_path, monkeypatch):
    import threading

    real_event = threading.Event
    waits = []
    done = real_event()
    beats = []

    class RecordingEvent:
        def __init__(self):
            self._event = real_event()

        def set(self):
            self._event.set()

        def is_set(self):
            return self._event.is_set()

        def wait(self, timeout=None):
            if timeout is None:
                return self._event.wait()
            waits.append(timeout)
            return self._event.is_set()

    class DummyRunner:
        def __init__(self, *args, **kwargs):
            pass

        def forever(self):
            assert done.wait(2)

        def stop(self):
            pass

    module = SimpleNamespace(Runner=DummyRunner, RUNNER_PROTOCOL=2, SlateHTTPError=RuntimeError)
    monkeypatch.setattr(connect, "_runner_module", lambda: module)
    monkeypatch.setattr(connect, "_make_event", RecordingEvent)

    def server(r):
        if r.url.path.endswith("/heartbeat"):
            beats.append(r)
            idx = len(beats)
            if idx in (2, 3, 4, 5, 6):
                return httpx.Response(503)
            if idx == 8:
                return httpx.Response(429)
            if idx == 9:
                done.set()
            return httpx.Response(200, json={"state": "connected"})
        return fake_server(r)

    with httpx.Client(transport=httpx.MockTransport(server)) as client:
        connect.connect_local(client=client, **options(tmp_path))
        assert connect.run_local(tmp_path / "connections/robot", client=client) == 0
    assert waits[:8] == [30, 5.0, 10.0, 20.0, 30, 30, 30, 5.0]


@pytest.mark.parametrize("status_code", [401, 403, 404, 410, 426])
def test_heartbeat_non_transient_stops_immediately_after_transient_errors(
    connect, tmp_path, monkeypatch, capsys, status_code
):
    import threading

    stopped = threading.Event()
    beats = []

    class DummyRunner:
        def __init__(self, *args, **kwargs):
            pass

        def forever(self):
            assert stopped.wait(2)

        def stop(self):
            stopped.set()

    module = SimpleNamespace(Runner=DummyRunner, RUNNER_PROTOCOL=2, SlateHTTPError=RuntimeError)
    monkeypatch.setattr(connect, "_runner_module", lambda: module)
    monkeypatch.setattr(connect, "HEARTBEAT_SECONDS", 0.01)

    def server(r):
        if r.url.path.endswith("/heartbeat"):
            beats.append(r)
            if len(beats) == 2:
                return httpx.Response(503, json={"detail": "LOCAL-TEST-SECRET"})
            if len(beats) == 3:
                raise httpx.ReadTimeout("LOCAL-TEST-SECRET")
            if len(beats) == 4:
                return httpx.Response(status_code, json={"detail": "LOCAL-TEST-SECRET"})
            return httpx.Response(200, json={"state": "connected"})
        return fake_server(r)

    with httpx.Client(transport=httpx.MockTransport(server)) as client:
        connect.connect_local(client=client, **options(tmp_path))
        with pytest.raises(connect.SetupError, match="heartbeat failed") as error:
            connect.run_local(tmp_path / "connections/robot", client=client)
        assert "SECRET" not in str(error.value)
    captured = capsys.readouterr()
    assert "SECRET" not in captured.out
    assert "SECRET" not in captured.err
    assert len(beats) == 4


@pytest.mark.parametrize("mode", ["once", "signal"])
def test_monitor_exits_promptly_during_backoff(connect, tmp_path, monkeypatch, mode):
    import signal
    import threading
    import time

    real_event = threading.Event
    in_backoff = real_event()
    stopped = real_event()
    beats = []

    class BackoffEvent:
        def __init__(self):
            self._event = real_event()
            self._waits = 0

        def set(self):
            self._event.set()

        def is_set(self):
            return self._event.is_set()

        def wait(self, timeout=None):
            if timeout is not None:
                self._waits += 1
                if self._waits == 1:
                    return self._event.is_set()
                in_backoff.set()
            return self._event.wait(timeout)

    class DummyRunner:
        def __init__(self, *args, **kwargs):
            pass

        def once(self, item=None):
            assert in_backoff.wait(2)
            return 0

        def forever(self):
            assert in_backoff.wait(2)
            signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
            assert stopped.wait(2)

        def stop(self):
            stopped.set()

    module = SimpleNamespace(Runner=DummyRunner, RUNNER_PROTOCOL=2, SlateHTTPError=RuntimeError)
    monkeypatch.setattr(connect, "_runner_module", lambda: module)
    monkeypatch.setattr(connect, "_make_event", BackoffEvent)

    def server(r):
        if r.url.path.endswith("/heartbeat"):
            beats.append(r)
            if len(beats) >= 2:
                return httpx.Response(503)
            return httpx.Response(200, json={"state": "connected"})
        return fake_server(r)

    with httpx.Client(transport=httpx.MockTransport(server)) as client:
        connect.connect_local(client=client, **options(tmp_path))
        started = time.monotonic()
        assert (
            connect.run_local(tmp_path / "connections/robot", client=client, once=(mode == "once"))
            == 0
        )
        elapsed = time.monotonic() - started
    assert elapsed < 3.0
    assert len(beats) == 2


def test_initial_startup_heartbeat_still_fails_fast_on_transient_error(
    connect, tmp_path, monkeypatch
):
    started = False

    class DummyRunner:
        def __init__(self, *args, **kwargs):
            pass

        def forever(self):
            nonlocal started
            started = True

        def stop(self):
            pass

    module = SimpleNamespace(Runner=DummyRunner, RUNNER_PROTOCOL=2, SlateHTTPError=RuntimeError)
    monkeypatch.setattr(connect, "_runner_module", lambda: module)

    def server(r):
        if r.url.path.endswith("/heartbeat"):
            return httpx.Response(503, json={"detail": "LOCAL-TEST-SECRET"})
        return fake_server(r)

    with httpx.Client(transport=httpx.MockTransport(server)) as client:
        connect.connect_local(client=client, **options(tmp_path))
        with pytest.raises(connect.SetupError) as error:
            connect.run_local(tmp_path / "connections/robot", client=client)
        assert error.value.transient is True
        assert error.value.status_code == 503
        assert "SECRET" not in str(error.value)
    assert not started


def test_doctor_wrong_identity_and_protocol_fail_before_mutations(connect, tmp_path):
    with httpx.Client(transport=httpx.MockTransport(fake_server)) as client:
        connect.connect_local(client=client, **options(tmp_path))
    calls = []

    def wrong(r):
        calls.append(r)
        if r.url.path.endswith("/me"):
            return httpx.Response(200, json={"account": {"id": "someone-else"}})
        return fake_server(r)

    with httpx.Client(transport=httpx.MockTransport(wrong)) as client:
        with pytest.raises(connect.SetupError, match="identity"):
            connect.run_local(tmp_path / "connections/robot", client=client)
        assert all(r.method == "GET" for r in calls)

    def outdated(r):
        assert r.method == "GET"
        return httpx.Response(200, json={"min_runner_protocol": 9999})

    with httpx.Client(transport=httpx.MockTransport(outdated)) as client:
        with pytest.raises(connect.SetupError, match="protocol"):
            connect.connect_local(client=client, **(options(tmp_path) | {"name": "another"}))
        assert not (tmp_path / "connections/another").exists()


@pytest.mark.parametrize("bad", [False, True, "exit", "timeout", "readback"])
def test_explicit_custom_probe(tmp_path, monkeypatch, bad):
    connect = load()
    beats, launches = [], []
    verified = None

    def server(request):
        nonlocal verified
        if request.url.path.endswith("/heartbeat"):
            check = json.loads(request.content)["check"]
            beats.append(check)
            verified = "2026-11-03T00:00:00Z" if check == "probe_passed" else None
            return httpx.Response(200, json={"state": "ready", "verified_at": verified})
        response = fake_server(request)
        if request.url.path.endswith("/agent-connections"):
            body = response.json()
            body["connections"][0]["capabilities"] = ["task", "probe"]
            if verified and bad != "readback":
                body["connections"][0].update(state="ready", verified_at=verified)
            return httpx.Response(200, json=body)
        return response

    def launch(argv, **kwargs):
        launches.append((argv, kwargs))
        payload = json.loads(kwargs["input"])
        assert set(payload) == {"nonce"}
        assert kwargs["cwd"] == str(tmp_path)
        if bad == "timeout":
            raise subprocess.TimeoutExpired(argv, 1, stderr="SECRET")
        return SimpleNamespace(
            returncode=1 if bad == "exit" else 0,
            stdout=json.dumps({"ok": True, "nonce": "wrong" if bad is True else payload["nonce"]}),
            stderr="SECRET",
        )

    with httpx.Client(transport=httpx.MockTransport(server)) as client:
        config = connect.connect_local(
            client=client, **(options(tmp_path) | {"probe_command": "python -V"})
        )
        directory = tmp_path / "connections/robot"
        monkeypatch.setattr(connect.subprocess, "run", launch)
        # Avoid mocking Windows ACL checks, which use subprocess.run too.
        monkeypatch.setattr(connect, "check_private", lambda path: None)
        assert connect.doctor(directory, client=client)["state"] == "connected"
        assert not launches and not beats
        if bad == "readback":
            with pytest.raises(connect.SetupError):
                connect.doctor(directory, client=client, test=True)
            assert not (directory / "probe-receipt.json").exists()
            return
        result = connect.doctor(directory, client=client, test=True)
        assert "SECRET" not in json.dumps(result)
        if bad:
            assert result["state"] == "needs_setup"
            assert "probe_passed" not in beats
            assert not (directory / "probe-receipt.json").exists()
        else:
            assert result["state"] == "ready"
            assert beats == ["probe_passed"]
            receipt = json.loads((directory / "probe-receipt.json").read_text())
            nonce = json.loads(launches[0][1]["input"])["nonce"]
            assert receipt["nonce_sha256"] == hashlib.sha256(nonce.encode()).hexdigest()
            assert nonce not in json.dumps(receipt)
            assert connect._proof_matches(config, directory)
            assert not connect._proof_matches(config | {"cwd": "different"}, directory)
            assert connect.doctor(directory, client=client)["state"] == "ready"
            assert len(launches) == 1


def test_work_kinds_are_narrow_and_cwd_bound(tmp_path):
    connect = load()
    config = options(tmp_path) | {"profile": "chosen"}
    env = connect._environment(config, tmp_path)
    assert env["SLATE_WORK_KINDS"] == "task"
    config["adapter"] = "hermes-cli"
    assert connect._environment(config, tmp_path)["SLATE_WORK_KINDS"] == "task"
    config["adapter"] = "hermes-gateway"
    env = connect._environment(config, tmp_path)
    assert env["SLATE_WORK_KINDS"] == "task,chat,doc"
    assert env["HERMES_CWD"] == str(tmp_path)


def test_real_custom_probe_and_ready_heartbeat(connect, tmp_path, client, alex, todo, make_account):
    agent, _ = make_account()
    paired = client.post(
        "/api/v1/agent-connections/pairings",
        headers=alex,
        json={"account_id": agent["id"], "label": "Probe only", "list_ids": [todo["id"]]},
    ).json()
    probe = tmp_path / "probe.py"
    probe.write_text(
        "import json,sys\np=json.load(sys.stdin)\n"
        'print(json.dumps({"ok": True, "nonce": p["nonce"]}))\n'
    )
    config = connect.connect_local(
        client=client,
        **(
            options(tmp_path)
            | {"code": paired["code"], "probe_command": f'"{sys.executable}" "{probe}"'}
        ),
    )
    directory = tmp_path / "connections/robot"
    assert connect.doctor(directory, client=client, test=True)["state"] == "ready"
    proof = json.loads((directory / "probe-receipt.json").read_text())
    assert connect.run_local(directory, client=client, once=True) == 2
    rows = client.get("/api/v1/agent-connections?account_id=" + agent["id"], headers=alex).json()[
        "connections"
    ]
    row = next(r for r in rows if r["id"] == config["connection_id"])
    assert row["state"] == "ready"
    assert row["verified_at"] == proof["verified_at"]
    connect.check_private(directory / "probe-receipt.json")


@pytest.mark.parametrize("adapter,cwd_var", [("claude-code", "CLAUDE_CWD"), ("codex", "CODEX_CWD")])
def test_claude_code_and_codex_adapter_capabilities_and_env(
    connect, tmp_path, monkeypatch, adapter, cwd_var
):
    fake_asset = tmp_path / f"{adapter}.py"
    fake_asset.write_text("# stub\n", encoding="utf-8")
    monkeypatch.setattr(connect, "_asset", lambda name: fake_asset)
    monkeypatch.setattr(connect.shutil, "which", lambda exe: str(fake_asset))

    config = options(tmp_path) | {"adapter": adapter, "command": None}
    assert connect._work_kinds(config) == ["task", "chat", "doc"]
    caps = connect._capabilities(config)
    assert set(caps) == {"task", "chat", "doc", "probe", "stop_verify"}
    env = connect._environment(config, tmp_path)
    assert env["SLATE_WORK_KINDS"] == "task,chat,doc"
    assert env[cwd_var] == str(tmp_path)
    assert "HERMES_PROFILE" not in env


@pytest.mark.parametrize(
    "plat,manager,expected_fragment",
    [
        ("linux", "systemd-user", "[Service]"),
        ("macos", "launchd", "com.smelterlabs.slate-connect.robot"),
        ("windows", "task-scheduler", "SlateConnect-robot"),
    ],
)
def test_install_service_dry_run_generates_native_specs(
    connect, tmp_path, plat, manager, expected_fragment
):
    with httpx.Client(transport=httpx.MockTransport(fake_server)) as client:
        connect.connect_local(client=client, **options(tmp_path))
    directory = tmp_path / "connections/robot"
    spec = connect.install_service(
        directory,
        root=tmp_path / "connections",
        platform=plat,
        dry_run=True,
    )
    assert spec["platform"] == plat
    assert spec["manager"] == manager
    assert spec["dry_run"] is True
    assert spec["installed"] is False
    assert expected_fragment in json.dumps(spec)
    assert "LOCAL-TEST-SECRET" not in json.dumps(spec)


def test_install_service_cli_dry_run(connect, tmp_path, capsys):
    with httpx.Client(transport=httpx.MockTransport(fake_server)) as client:
        connect.connect_local(client=client, **options(tmp_path))
    rc = connect.main(
        [
            "--root",
            str(tmp_path / "connections"),
            "install-service",
            "robot",
            "--platform",
            "linux",
            "--dry-run",
        ]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["manager"] == "systemd-user"
    assert "ExecStart=" in out["content"]


def test_install_service_preserves_runtime_env_and_keeps_secrets_out_of_dry_run(
    connect, tmp_path, monkeypatch
):
    fake_asset = tmp_path / "hermes.py"
    fake_asset.write_text("# stub\n", encoding="utf-8")
    monkeypatch.setattr(connect, "_asset", lambda name: fake_asset)
    monkeypatch.setenv("PATH", "/custom/bin:/usr/bin")
    monkeypatch.setenv("CLAUDE_CLI", "/opt/bin/claude-custom")
    monkeypatch.setenv("MY_GATEWAY_KEY", "SUPER-SECRET-KEY-VALUE")

    # 1. Claude Code connection captures PATH + CLAUDE_CLI across all 3 platforms
    monkeypatch.setattr(connect.shutil, "which", lambda exe: "/opt/bin/claude-custom")
    with httpx.Client(transport=httpx.MockTransport(fake_server)) as client:
        connect.connect_local(
            client=client,
            **(
                options(tmp_path)
                | {"name": "claude-bot", "adapter": "claude-code", "command": None}
            ),
        )
    claude_dir = tmp_path / "connections/claude-bot"
    for plat, marker in [
        ("linux", 'Environment="CLAUDE_CLI=/opt/bin/claude-custom"'),
        ("macos", "<key>CLAUDE_CLI</key><string>/opt/bin/claude-custom</string>"),
        ("windows", 'set "CLAUDE_CLI=/opt/bin/claude-custom"'),
    ]:
        spec = connect.install_service(
            claude_dir, root=tmp_path / "connections", platform=plat, dry_run=True
        )
        assert spec["env"]["PATH"] == "/custom/bin:/usr/bin"
        assert spec["env"]["CLAUDE_CLI"] == "/opt/bin/claude-custom"
        assert marker in spec["content"]
        assert "PATH" in spec["content"]

    # 2. Hermes gateway with runtime_key_env keeps secrets out of dry-run and avoids shell sourcing
    monkeypatch.setenv("MY_GATEWAY_KEY", "SUPER-SECRET $HOME ; `whoami`")
    with httpx.Client(transport=httpx.MockTransport(fake_server)) as client:
        connect.connect_local(
            client=client,
            **(
                options(tmp_path)
                | {
                    "name": "hermes-bot",
                    "adapter": "hermes-gateway",
                    "command": None,
                    "profile": "default",
                    "endpoint": "http://127.0.0.1:8642",
                    "runtime_key_env": "MY_GATEWAY_KEY",
                }
            ),
        )
    hermes_dir = tmp_path / "connections/hermes-bot"
    for plat, marker in [
        ("linux", "EnvironmentFile="),
        ("windows", "service.env"),
    ]:
        spec = connect.install_service(
            hermes_dir, root=tmp_path / "connections", platform=plat, dry_run=True
        )
        assert spec["secret_env_names"] == ["MY_GATEWAY_KEY"]
        assert spec["env_file"] and spec["env_file"].endswith("service.env")
        assert marker in spec["content"]
        assert "SUPER-SECRET" not in json.dumps(spec)

    mac_spec = connect.install_service(
        hermes_dir, root=tmp_path / "connections", platform="macos", dry_run=True
    )
    assert mac_spec["secret_env_names"] == ["MY_GATEWAY_KEY"]
    assert mac_spec["env_file"] is None
    assert "/bin/sh" not in mac_spec["content"]
    assert "SUPER-SECRET" not in json.dumps(mac_spec)

    # Non-dry-run macOS install writes XML-escaped secret into plist EnvironmentVariables directly
    fake_home = tmp_path / "mac-home"
    monkeypatch.setattr(connect.Path, "home", classmethod(lambda cls: fake_home))
    monkeypatch.setattr(
        connect.subprocess,
        "run",
        lambda cmd, **kw: SimpleNamespace(returncode=0, stdout="", stderr=""),
    )
    monkeypatch.setattr(connect, "check_private", lambda path: None)
    installed = connect.install_service(
        hermes_dir, root=tmp_path / "connections", platform="macos", dry_run=False
    )
    plist_text = Path(installed["path"]).read_text(encoding="utf-8")
    assert "/bin/sh" not in plist_text
    assert "<key>MY_GATEWAY_KEY</key><string>SUPER-SECRET $HOME ; `whoami`</string>" in plist_text
    assert "SUPER-SECRET" not in json.dumps(installed)


