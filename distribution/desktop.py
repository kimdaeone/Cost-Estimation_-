"""Windows desktop host for the packaged local review page."""
import argparse
import ctypes
import json
import msvcrt
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import uuid
import webbrowser

EDITION = Path(__file__).resolve().parent.parent
VERSION = (EDITION / "version.txt").read_text("utf-8").strip()
os.environ["TAKEOFF_RELEASE_VERSION"] = VERSION

from server import Handler, Projects, RequestError, ThreadingHTTPServer, WWW, encode_json, write_json


class DesktopServer(ThreadingHTTPServer):
    # Let in-flight uploads and approvals finish before releasing the process lock.
    daemon_threads = False

    def start_workspace(self, default, extractor):
        self.workspace_lock = threading.RLock()
        self.default_folder = self.work_folder = default
        self.preference = default / ".workspace.json"
        self.extractor = extractor
        self.projects = None
        self.workspace_revision = uuid.uuid4().hex
        self.problem = ""
        try:
            if self.preference.exists():
                selected = json.loads(self.preference.read_bytes())["path"]
                if not isinstance(selected, str) or not Path(selected).is_absolute():
                    raise ValueError("invalid workspace")
                self.work_folder = Path(selected)
            self.activate(self.work_folder, save=False)
        except (OSError, ValueError, KeyError, RequestError):
            self.problem = "저장한 작업 폴더를 열 수 없습니다. 폴더 연결을 확인하거나 다른 폴더를 선택하세요."

    def activate(self, path, save=True):
        if not path.is_absolute() or not path.is_dir():
            raise RequestError(400, "사용할 수 있는 폴더의 전체 경로를 지정하세요.")
        path = path.resolve()
        versions = self.default_folder.parent / "versions"
        if (path.is_relative_to(EDITION) or path.is_relative_to(versions)
                or path == self.default_folder.parent):
            raise RequestError(400, "프로그램 설치 폴더 이외의 작업 폴더를 선택하세요.")
        same = self.projects is not None and path == self.work_folder
        store = self.projects if same else None
        try:
            if not same:
                store = DesktopProjects(path, self.extractor, path == self.default_folder)
            # Test the same creation rights used when saving a new DWG.
            with tempfile.TemporaryFile(dir=path):
                pass
            if save:
                write_json(self.preference, {"path": str(path)})
        except (OSError, ValueError) as error:
            if not same and store:
                store.close()
            raise RequestError(409, "폴더에 저장할 수 없습니다. 사용 중인 실행기와 폴더 권한을 확인하세요.") from error
        if not same and self.projects:
            self.projects.close()
        if not same:
            self.workspace_revision = uuid.uuid4().hex
        self.projects, self.work_folder, self.problem = store, path, ""

    def workspace(self):
        available = self.projects is not None and self.work_folder.is_dir()
        return dict(path=str(self.work_folder), defaultPath=str(self.default_folder), available=available,
                    error=self.problem if available else self.problem or "작업 폴더에 연결할 수 없습니다.",
                    recentProject=next(iter(self.projects.recent), "") if available else "")


class DesktopHandler(Handler):
    def route(self, path):
        host = self.server
        if self.command == "GET" and path in ("/", "/index.html"):
            html = (WWW / "index.html").read_text("utf8")
            tag = '<meta name="takeoff-workspace" content="' + host.workspace_revision + '">'
            return self.respond(200, html.replace("</head>", tag + "</head>").encode(), "text/html; charset=utf-8")
        if path == "/api/local-workspace" and self.command == "GET":
            with host.workspace_lock:
                return self.respond(200, encode_json(host.workspace()), "application/json")
        if path in ("/api/local-workspace", "/api/local-workspace-picker") and self.command == "POST":
            if (self.headers.get("Origin") != host.instance["url"].rstrip("/")
                    or self.headers.get("X-Takeoff-Action") != "workspace"):
                raise RequestError(403, "실행기 화면에서 작업 폴더를 선택하세요.")
            self.check_revision()
            if path.endswith("-picker"):
                picker = subprocess.run([str(EDITION / "TakeoffApp.exe"), "--pick-work-folder", str(host.work_folder)],
                                        capture_output=True, check=True)
                return self.respond(200, encode_json({"path": picker.stdout.decode("utf-8")}), "application/json")
            try:
                value = json.loads(self.read_body(32768))["path"]
                if value is not None and (not isinstance(value, str) or not value.strip()):
                    raise ValueError()
                folder = host.default_folder if value is None else Path(value)
            except (ValueError, TypeError, KeyError) as error:
                raise RequestError(400, "작업 폴더 경로를 입력하세요.") from error
            with host.workspace_lock:
                self.check_revision()
                host.activate(folder)
                return self.respond(200, encode_json(host.workspace()), "application/json")
        if self.command == "GET" and path == "/api/local-instance":
            return self.respond(200, encode_json(self.server.instance), "application/json")
        if self.command == "GET" and path == "/api/local-projects":
            with host.workspace_lock:
                entries = list(host.projects.recent.items()) if host.projects else []
            return self.respond(200, encode_json(entries), "application/json")
        if self.command == "POST" and path == "/api/local-exit":
            if (self.headers.get("Origin") != self.server.instance["url"].rstrip("/")
                    or self.headers.get("X-Takeoff-Action") != "exit"):
                raise RequestError(403, "실행기 화면에서 종료하세요.")
            self.respond(200, b"{}", "application/json")
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return
        if path.startswith("/api/"):
            with host.workspace_lock:
                self.check_revision()
                if not host.projects or not host.work_folder.is_dir():
                    raise RequestError(409, "작업 폴더에 연결한 후 다시 시도하세요.")
                return super().route(path)
        return super().route(path)

    def check_revision(self):
        revision = self.headers.get("X-Takeoff-Workspace")
        if revision is not None and revision != self.server.workspace_revision:
            raise RequestError(409, "다른 창에서 작업 폴더를 변경했습니다. 페이지를 새로 열어 주세요.")

    def log_message(self, *args):
        pass


class DesktopProjects(Projects):
    def __init__(self, folder, extractor, default):
        super().__init__(folder, extractor)
        self.recent_file = folder / (".recent.json" if default else ".takeoff-recent.json")
        try:
            saved = json.loads(self.recent_file.read_bytes())
        except (OSError, ValueError):
            saved = {}
        self.recent = {pid: name for pid, name in (saved.items() if isinstance(saved, dict) else ())
                       if re.fullmatch(r"[0-9a-f]{32}", pid) and (folder / pid / "project.json").is_file()}
        self.lease = (folder / ".takeoff-workspace.lock").open("a+b")
        try:
            self.lease.seek(0)
            msvcrt.locking(self.lease.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            self.lease.close()
            raise

    def close(self):
        self.lease.close()

    def remember(self, project):
        with self.lock:
            pid = project["id"]
            if next(iter(self.recent), None) != pid:
                self.recent = {pid: project["name"], **self.recent}
                write_json(self.recent_file, self.recent)
        return project

    def create(self, filename, raw):
        return self.remember(super().create(filename, raw))

    def get(self, pid):
        return self.remember(super().get(pid))


def open_active(folder):
    for _ in range(50):
        try:
            state = json.loads((folder / ".active.json").read_bytes())
            if re.fullmatch(r"http://127\.0\.0\.1:[1-9]\d{0,4}/", state["url"]):
                webbrowser.open(state["url"])
                return
        except (ValueError, KeyError, OSError):
            pass
        time.sleep(0.1)


def run():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=18766)
    parser.add_argument("--data-dir", type=Path, default=Path(os.environ["LOCALAPPDATA"]) / "Takeoff" / "projects")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--probe", action="store_true")
    args = parser.parse_args()
    extractor = EDITION / "extractor" / "Extractor.exe"
    if args.probe:
        for name in ("index.html", "app.js", "desktop.js"):
            if not (WWW / name).is_file():
                raise FileNotFoundError(name)
        subprocess.run([str(extractor), "--probe"], check=True, capture_output=True, timeout=30,
                       creationflags=subprocess.CREATE_NO_WINDOW)
        return
    folder = args.data_dir.resolve()
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / ".active.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            if not args.no_browser:
                open_active(folder)
            return
        state = folder / ".active.json"
        state.unlink(missing_ok=True)
        try:
            with DesktopServer(("127.0.0.1", args.port), DesktopHandler) as server:
                url = f"http://127.0.0.1:{server.server_port}/"
                server.start_workspace(folder, extractor)
                server.instance = {"url": url, "version": VERSION, "pid": os.getpid()}
                write_json(state, server.instance)
                if not args.no_browser:
                    first = server.workspace()["recentProject"]
                    webbrowser.open(url + ("?project=" + first if first else ""))
                server.serve_forever()
        finally:
            state.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        run()
    except Exception as error:
        if sys.stderr:
            traceback.print_exc()
        if "--no-browser" not in sys.argv and "--probe" not in sys.argv:
            ctypes.windll.user32.MessageBoxW(None, str(error), "도면 적산 실행 오류", 16)
        sys.exit(1)
