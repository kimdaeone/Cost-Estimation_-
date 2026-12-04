"""Build a Windows x64 edition from pinned runtime and application inputs."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from urllib.request import urlopen
from zipfile import ZipFile, ZIP_DEFLATED

HERE = Path(__file__).resolve().parent
MVP = HERE.parent / "mvp"
PYTHON_ZIP = "python-3.13.12-embed-amd64.zip"
PYTHON_URL = "https://www.python.org/ftp/python/3.13.12/" + PYTHON_ZIP
PYTHON_HASH = "76f238f606250c87c6beac75dccd35ee99070a13490555936abb6cb64ecce3d0"
WHEELS = {
    "openpyxl==3.1.5": ("openpyxl-3.1.5-py2.py3-none-any.whl", "5282c12b107bffeef825f4617dc029afaf41d0ea60823bbb665ef3079dc79de2"),
    "et-xmlfile==2.0.0": ("et_xmlfile-2.0.0-py3-none-any.whl", "7a91720bc756843502c3b7504c77b8fe44217c85c537d85037f0f536151b2caa"),
}
LICENSES = {
    "ACadSharp.txt": ("https://raw.githubusercontent.com/DomCR/ACadSharp/90c6f871ff6f37a66170316ebd7a736c1b1ca828/LICENSE",
                     "3ca5f3195b1f3056543596f7bb413bb143484c53ca9def699af8f7964f509190"),
    "NetTopologySuite.txt": ("https://raw.githubusercontent.com/NetTopologySuite/NetTopologySuite/97d26b92586448b52d5a4f0c060217f94f882c75/License.md",
                           "81be2ef7f10ff8f27339062bf1a9182c1f8b3a4fe7882699fc328a1a8f8b2693"),
}
MODULES = ("server", "estimate", "estimate_catalog", "estimate_layout", "explicit_materials",
           "member_takeoff", "quantity_reference", "review_workbook", "schedule_inventory")


def digest(file):
    with file.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def download(file, url, checksum):
    if file.is_file() and digest(file) == checksum:
        return
    with urlopen(url, timeout=90) as response, file.open("wb") as destination:
        shutil.copyfileobj(response, destination)
    if digest(file) != checksum:
        raise RuntimeError("Unexpected SHA-256 for " + file.name)


def build(root, version, cache):
    runtime = root / "runtime"
    app = root / "app"
    notices = root / "licenses"
    notices.mkdir()
    app.mkdir()
    (root / "version.txt").write_text(version + "\n", "ascii")
    download(cache / PYTHON_ZIP, PYTHON_URL, PYTHON_HASH)
    with ZipFile(cache / PYTHON_ZIP) as z:
        z.extractall(runtime)
    (runtime / "python313._pth").write_text("python313.zip\n.\n../app\n../lib\n", "ascii")
    shutil.copyfile(runtime / "LICENSE.txt", notices / "Python.txt")
    for requirement, (filename, expected) in WHEELS.items():
        wheel = cache / filename
        if not wheel.exists():
            subprocess.run([sys.executable, "-m", "pip", "download", "--only-binary=:all:", "--no-deps",
                            "-d", cache, requirement], check=True)
        if digest(wheel) != expected:
            raise RuntimeError("Unexpected SHA-256 for " + filename)
        with ZipFile(wheel) as z:
            z.extractall(root / "lib")
            for name in z.namelist():
                if Path(name).name.lower().startswith("licen"):
                    (notices / (requirement.split("==")[0] + ".txt")).write_bytes(z.read(name))
    for name, (url, sha) in LICENSES.items():
        download(cache / name, url, sha)
        shutil.copyfile(cache / name, notices / name)
    for module in MODULES:
        shutil.copy2(MVP / (module + ".py"), app)
    shutil.copy2(HERE / "desktop.py", app)
    www = app / "www"
    shutil.copytree(MVP / "www", www)
    shutil.copy2(HERE / "desktop.js", www)
    index = www / "index.html"
    html = index.read_text("utf-8")
    index.write_text(html.replace("</head>", '<script defer src="/desktop.js"></script></head>'), "utf-8")
    csc = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    subprocess.run([csc, "/nologo", "/codepage:65001", "/target:winexe", "/platform:x64", "/r:System.Windows.Forms.dll",
                    "/out:" + str(root / "TakeoffApp.exe"), HERE / "TakeoffApp.cs"], check=True)
    extractor = root / "extractor"
    subprocess.run(["dotnet", "publish", MVP / "Extractor/Extractor.csproj", "-c", "Release", "-r",
                    "win-x64", "--self-contained", "true", "-p:DebugType=None", "-p:DebugSymbols=false",
                    "-o", extractor, "--nologo"], check=True)
    deps = json.loads((extractor / "Extractor.deps.json").read_text("utf-8-sig"))["libraries"]
    name, = [k for k in deps if k.lower().startswith("runtimepack.microsoft.netcore.app.runtime.win-x64/")]
    cache_info = subprocess.check_output(["dotnet", "nuget", "locals", "global-packages", "--list"],
                                         encoding="utf-8").strip()
    runtime_nuget = Path(cache_info.split(": ", 1)[1]) / "microsoft.netcore.app.runtime.win-x64" / name.split("/")[1]
    for license_file in ("LICENSE.TXT", "THIRD-PARTY-NOTICES.TXT"):
        shutil.copy2(runtime_nuget / license_file, notices / ("dotnet-" + license_file))
    subprocess.run([root / "TakeoffApp.exe", "--probe"], check=True, timeout=120)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    cache = Path(tempfile.gettempdir()) / "takeoff-pkg-inputs"
    cache.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="takeoff-win-") as temp:
        root = Path(temp)
        build(root, args.version, cache)
        archive = output / "takeoff-windows.zip"
        with ZipFile(archive, "w", ZIP_DEFLATED, compresslevel=4) as zipped:
            for file in sorted(root.rglob("*")):
                if file.is_file():
                    zipped.write(file, file.relative_to(root))
        (output / "takeoff-windows.sha256").write_text(digest(archive) + "  " + archive.name + "\n", "ascii")
        print(archive)


if __name__ == "__main__":
    main()
