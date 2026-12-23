"""The website's own code, for tests that keep one thing in one place."""

from pathlib import Path

from django.conf import settings


def source_files() -> dict[str, str]:
    """{path: what is in it} for every Python file, without the migrations and the tests."""
    root = Path(settings.BASE_DIR)
    packages = [folder for folder in root.iterdir() if (folder / "__init__.py").exists() and folder.name != "tests"]
    return {str(path.relative_to(root)): path.read_text() for package in packages for path in package.rglob("*.py")
            if "migrations" not in path.parts}
