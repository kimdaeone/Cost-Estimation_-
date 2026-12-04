"""Run the Windows launcher against a local release channel with ordinary broken releases."""
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from zipfile import ZipFile


class Feed(BaseHTTPRequestHandler):
    def do_GET(self):
        fixtures = self.server.fixtures
        if self.path not in fixtures:
            self.send_error(404)
            return
        body = fixtures[self.path]
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@unittest.skipUnless(os.name == "nt", "Windows bootstrap")
class LauncherFailureTest(unittest.TestCase):
    def test_update_and_recovery(self):
        with TemporaryDirectory() as directory, ThreadingHTTPServer(("127.0.0.1", 0), Feed) as server:
            root = Path(directory)
            start = "http://127.0.0.1:" + str(server.server_port)
            script = Path(__file__).resolve().parents[1] / "build-launcher.ps1"
            subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script),
                            "-LatestUrl", start + "/latest", "-OutDir", str(root)], check=True)
            source = root / "App.cs"
            # Keep this test independent of app build time. The real-engine install/upgrade
            # scenario covers the user's DWG and approval workbook separately.
            source.write_text("""
using System;
using System.IO;
using System.Diagnostics;
using System.Threading;
public class App {
 public static int Main(string[] args) {
    var dir=AppDomain.CurrentDomain.BaseDirectory;
    var mode=File.ReadAllText(Path.Combine(dir,"mode"));
    if (args[0]=="--probe") return mode=="probe-error" ? 1 : 0;
    if (mode=="start-error") return 3;
    var version=File.ReadAllText(Path.Combine(dir,"version.txt"));
    var marker=Path.Combine(args[1],".active.json");
    File.WriteAllText(marker,"{\\\"pid\\\":"+Process.GetCurrentProcess().Id+",\\\"version\\\":\\\""+version+"\\\"}");
    Thread.Sleep(700);
    File.Delete(marker);
    return 0;
 }
}""", encoding="utf-8")
            exe = root / "TakeoffApp.exe"
            csc = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
            subprocess.run([str(csc), "/nologo", "/target:winexe", "/out:" + str(exe), str(source)], check=True)
            server.fixtures = {}
            Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.shutdown)
            home = root / "사용자 폴더"
            current = home / "current.json"

            def publish(build, mode="good", digest=True, marker=None):
                tag = f"v1.0.{build}"
                buf = BytesIO()
                with ZipFile(buf, "w") as package:
                    package.write(exe, "TakeoffApp.exe")
                    package.writestr("version.txt", marker or tag)
                    package.writestr("mode", mode)
                payload = buf.getvalue()
                name = "takeoff-windows.zip"
                hash_name = "takeoff-windows.sha256"
                server.fixtures = {
                    "/latest": json.dumps({"tag_name": tag, "assets": [
                        {"name": n, "browser_download_url": start + "/" + n} for n in (name, hash_name)
                    ]}).encode(),
                    "/" + name: payload,
                    "/" + hash_name: ((sha256(payload).hexdigest() if digest else "0" * 64) + "  " + name).encode(),
                }

            def run(check=True):
                installed = home / "TakeoffLauncher.exe"
                binary = installed if installed.exists() else root / "TakeoffLauncher.exe"
                return subprocess.run([str(binary), "--home", str(home)] + (["--check-only"] if check else []),
                                      timeout=45).returncode

            def edition():
                return json.loads(current.read_bytes())["version"]

            publish(1, digest=False)
            self.assertNotEqual(run(), 0)
            self.assertFalse(current.exists())
            publish(1)
            self.assertEqual(run(), 0)
            self.assertEqual(edition(), "v1.0.1")
            for settings in ({"digest": False}, {"marker": "v1.0.1"}, {"mode": "probe-error"}):
                publish(2, **settings)
                self.assertEqual(run(), 0)
                self.assertEqual(edition(), "v1.0.1")
            publish(2, mode="start-error")
            self.assertEqual(run(check=False), 0)
            self.assertEqual(edition(), "v1.0.1")
            self.assertEqual(json.loads(current.read_bytes())["failedStart"], "v1.0.2")
            self.assertEqual(run(), 0)
            self.assertEqual(edition(), "v1.0.1")
            publish(3)
            self.assertEqual(run(), 0)
            self.assertEqual(edition(), "v1.0.3")
            publish(1)
            self.assertEqual(run(), 0)
            self.assertEqual(edition(), "v1.0.3")
            server.fixtures = {}
            self.assertEqual(run(), 0)
            self.assertEqual(edition(), "v1.0.3")
            publish(4)
            self.assertEqual(run(), 0)
            self.assertEqual({d.name for d in (home / "versions").iterdir()}, {"v1.0.3", "v1.0.4"})
            server.shutdown()


if __name__ == "__main__":
    unittest.main()
