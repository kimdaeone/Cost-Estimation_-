"""Create a new CAD fixture for the lifetime of an individual test."""
from pathlib import Path
import subprocess


def create_drawing(directory, name="fixture.dwg"):
    path = Path(directory) / name
    project = Path(__file__).parent / "SyntheticDrawing" / "SyntheticDrawing.csproj"
    subprocess.run(["dotnet", "run", "--project", project, "-c", "Release", "--", path], check=True)
    return path
