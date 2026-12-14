"""Executable launcher boundary coverage; full extracted-wheel smoke is separate."""

import hashlib
import http.client
import json
import os
import selectors
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_plugin_launcher_streams_preview_url_while_server_is_alive(tmp_path):
    """Exercise actual launcher, CLI, and HTTP server without dependency downloads.

    Use real uv with an empty offline project. The engine and its dependencies
    come from the test environment. The CLI reserves stdout for its final JSON
    result and streams the URL on stderr.
    """
    plugin = tmp_path / "plugin"
    scripts = plugin / "scripts"
    scripts.mkdir(parents=True)
    launcher = scripts / "run-review.py"
    shutil.copyfile(ROOT / "plugins/metesparser/scripts/run-review.py", launcher)
    runtime = plugin / "runtime"
    runtime.mkdir()
    (runtime / "pyproject.toml").write_text(
        '[project]\nname = "offline-preview"\nversion = "0.0.0"\nrequires-python = ">=3.11"\n',
        encoding="utf-8",
    )
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "XDG_CACHE_HOME": str(tmp_path / "cache"),
        "UV_OFFLINE": "1",
        "UV_PYTHON_DOWNLOADS": "never",
        "UV_PYTHON": sys.executable,
        "PYTHONPATH": os.pathsep.join(p for p in sys.path if os.path.isabs(p)),
    }
    subprocess.run(["uv", "lock"], cwd=runtime, env=env, check=True, timeout=15)
    hashes = {
        name: hashlib.sha256((runtime / name).read_bytes()).hexdigest()
        for name in ("pyproject.toml", "uv.lock")
    }
    fingerprint = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
    (runtime / "engine.json").write_text(json.dumps({"fingerprint": fingerprint, "sha256": hashes}))
    output = tmp_path / "display"
    output.mkdir()
    files = {}
    for name, content in (
        ("online-map.html", b"<html>online</html>"),
        ("dashboard.html", b"<html>offline</html>"),
    ):
        (output / name).write_bytes(content)
        files[name] = hashlib.sha256(content).hexdigest()
    (output / "source.json").write_text("private source")
    (output / "web-map-manifest.json").write_text(
        json.dumps({"schema_version": "1.0", "files": files})
    )
    with socket.socket() as reserve:
        reserve.bind(("127.0.0.1", 0))
        port = reserve.getsockname()[1]
    process = subprocess.Popen(
        [sys.executable, str(launcher), "serve-map", str(output), "--port", str(port)],
        cwd=tmp_path,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    try:
        assert process.stderr is not None
        expected = f"Map preview: http://localhost:{port}/online-map.html".encode()
        stderr = b""
        deadline = time.monotonic() + 10
        with selectors.DefaultSelector() as selector:
            selector.register(process.stderr, selectors.EVENT_READ)
            # uv may print setup messages before the URL on first launch.
            while expected not in stderr.splitlines():
                remaining = deadline - time.monotonic()
                assert remaining > 0 and selector.select(timeout=remaining), stderr
                chunk = os.read(process.stderr.fileno(), 4096)
                assert chunk, stderr
                stderr += chunk
        assert process.poll() is None, "URL must arrive before the preview exits"
        assert (tmp_path / "cache" / "metesparser" / fingerprint / "venv" / "pyvenv.cfg").is_file()
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        try:
            connection.request("GET", "/online-map.html", headers={"Host": f"localhost:{port}"})
            response = connection.getresponse()
            assert response.status == 200
            assert response.getheader("Referrer-Policy") == "strict-origin"
            assert response.read() == b"<html>online</html>"
            connection.request("GET", "/source.json", headers={"Host": f"localhost:{port}"})
            denied = connection.getresponse()
            assert denied.status == 404
            assert b"private source" not in denied.read()
        finally:
            connection.close()
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGINT)
        try:
            process.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.communicate(timeout=3)
    with socket.socket() as probe:
        assert probe.connect_ex(("127.0.0.1", port)) != 0, "Preview left an orphan listener"
