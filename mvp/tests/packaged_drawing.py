"""Verify the release archive can read our authored test DWG without a system SDK."""
import json
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import time
from urllib.request import Request, urlopen


from synthetic_drawing import create_drawing


def verify(edition):
    with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory(prefix="현장 A ") as workspace:
        fixture = create_drawing(directory)
        env = dict(os.environ, PATH=os.path.join(os.environ["WINDIR"], "System32"))
        proc = subprocess.Popen([edition / "TakeoffApp.exe", "--no-browser", "--port", "0",
                                 "--data-dir", directory], env=env)
        try:
            record = Path(directory) / ".active.json"
            deadline = time.monotonic() + 45
            while not record.exists() and time.monotonic() < deadline and proc.poll() is None:
                time.sleep(0.1)
            instance = json.loads(record.read_bytes())
            assert instance["pid"] == proc.pid
            base = instance["url"]
            select = Request(base + "api/local-workspace", data=json.dumps({"path": workspace}).encode(),
                             headers={"Origin": base.rstrip("/"), "X-Takeoff-Action": "workspace",
                                      "Content-Type": "application/json"})
            with urlopen(select, timeout=10) as reply:
                assert Path(json.load(reply)["path"]).samefile(workspace)
            request = Request(base + "api/drawings", data=fixture.read_bytes(),
                              headers={"X-Filename": fixture.name})
            with urlopen(request, timeout=90) as reply:
                project = json.load(reply)
            assert project["source"]["modelEntityCount"] > 0
            assert project["createdWithVersion"] == (edition / "version.txt").read_text().strip()
            assert (Path(workspace) / project["id"] / "source.dwg").read_bytes() == fixture.read_bytes()
            assert not (Path(directory) / project["id"]).exists()
            with urlopen(base + "api/local-workspace", timeout=10) as reply:
                assert json.load(reply)["recentProject"] == project["id"]
            request = Request(base + "api/local-exit", data=b"",
                              headers={"Origin": base.rstrip("/"), "X-Takeoff-Action": "exit"})
            with urlopen(request, timeout=10):
                pass
            assert proc.wait(timeout=15) == 0
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=15)


if __name__ == "__main__":
    verify(Path(sys.argv[1]).resolve())
