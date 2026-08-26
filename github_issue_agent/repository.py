"""Repository analysis and file handling."""

import os
import difflib
import subprocess
from pathlib import Path
from typing import Iterator
from dataclasses import dataclass


# Patterns to skip when indexing
SKIP_DIRS = {
    ".git", "__pycache__", "node_modules", ".venv", "venv",
    "dist", "build", ".tox", ".pytest_cache", ".mypy_cache",
    ".idea", ".vscode", "coverage", "htmlcov", "*.egg-info"
}

# Source file extensions
SOURCE_EXTENSIONS = {
    ".py", ".js", ".ts", ".jsx", ".tsx", ".java", ".go", ".rs",
    ".c", ".cpp", ".h", ".hpp", ".cs", ".rb", ".php", ".swift",
    ".kt", ".scala", ".html", ".css", ".scss", ".sass", ".less",
    ".json", ".yaml", ".yml", ".xml", ".toml", ".ini", ".cfg",
    ".sh", ".bash", ".md", ".rst", ".txt"
}

# Binary patterns to skip
SKIP_PATTERNS = {
    "*.pyc", "*.pyo", "*.so", "*.dylib", "*.dll", "*.exe",
    "*.png", "*.jpg", "*.jpeg", "*.gif", "*.ico", "*.svg",
    "*.pdf", "*.zip", "*.tar", "*.gz", "*.mp3", "*.mp4",
    "*.db", "*.sqlite", "*.lock", "*.sum"
}


def should_skip(path: Path) -> bool:
    """Check if path should be skipped."""
    name = path.name

    # Check directory skip patterns
    for pattern in SKIP_DIRS:
        if pattern.startswith("*"):
            if pattern[1:] in name:
                return True
        elif name == pattern:
            return True

    # Check binary patterns
    for pattern in SKIP_PATTERNS:
        if pattern.startswith("*"):
            if name.endswith(pattern[1:]):
                return True

    return False


def is_source_file(path: Path) -> bool:
    """Check if file is a source file."""
    return path.suffix in SOURCE_EXTENSIONS


@dataclass
class FileInfo:
    """File information."""
    path: Path
    relative_path: str
    size: int
    content: str


class RepositoryAnalyzer:
    """Analyzes repository structure and extracts relevant code."""

    def __init__(self, repo_path: Path, max_file_size: int = 100000):
        self.repo_path = Path(repo_path)
        self.max_file_size = max_file_size

    def get_file_tree(self, max_depth: int = 3, max_lines: int = 100) -> str:
        """Get a compact file tree representation."""
        lines = []

        for root, dirs, files in os.walk(self.repo_path):
            root_path = Path(root)
            rel_path = root_path.relative_to(self.repo_path)
            depth = len(rel_path.parts)

            # Skip certain directories
            if depth > max_depth:
                dirs.clear()
                continue

            # Filter directories
            dirs[:] = [d for d in dirs if not should_skip(root_path / d)]

            # Add directory entry
            if str(rel_path) != ".":
                indent = "  " * (depth - 1)
                lines.append(f"{indent}{rel_path.name}/")

            # Add files
            for file in sorted(files):
                file_path = root_path / file
                if should_skip(file_path):
                    continue
                indent = "  " * depth
                lines.append(f"{indent}{file}")

            if len(lines) >= max_lines:
                lines.append("... [truncated]")
                break

        return "\n".join(lines)

    def iter_source_files(self) -> Iterator[FileInfo]:
        """Iterate over all source files in repository."""
        for root, dirs, files in os.walk(self.repo_path):
            root_path = Path(root)

            # Filter directories in-place
            dirs[:] = [d for d in dirs if not should_skip(root_path / d)]

            for file in files:
                file_path = root_path / file

                if should_skip(file_path):
                    continue

                if not is_source_file(file_path):
                    continue

                try:
                    size = file_path.stat().st_size
                    if size > self.max_file_size:
                        continue

                    content = file_path.read_text(encoding="utf-8", errors="replace")
                    if not content.strip():
                        continue

                    yield FileInfo(
                        path=file_path,
                        relative_path=str(file_path.relative_to(self.repo_path)),
                        size=size,
                        content=content
                    )
                except Exception:
                    continue

    def get_file_content(self, relative_path: str) -> str:
        """Get content of a specific file."""
        file_path = self.repo_path / relative_path

        if not file_path.exists():
            raise FileNotFoundError(f"File not found: {relative_path}")

        return file_path.read_text(encoding="utf-8", errors="replace")

    def search_files(self, keywords: list[str], max_results: int = 20) -> list[FileInfo]:
        """Search for files matching keywords."""
        results = []
        keywords_lower = [k.lower() for k in keywords]

        for file_info in self.iter_source_files():
            # Check filename
            filename_lower = file_info.path.name.lower()
            content_lower = file_info.content.lower()

            score = 0
            for keyword in keywords_lower:
                if keyword in filename_lower:
                    score += 2
                if keyword in content_lower:
                    score += 1

            if score > 0:
                results.append((score, file_info))

        results.sort(key=lambda x: x[0], reverse=True)
        return [f for _, f in results[:max_results]]

    def write_file(self, relative_path: str, content: str) -> None:
        """Write content to a file."""
        file_path = self.repo_path / relative_path
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text(content, encoding="utf-8")

    def validate_and_build_replacements(
        self, replacements: dict[str, str]
    ) -> tuple[bool, str, str]:
        """Ensure replacement contents produce a local Git diff."""
        if not replacements:
            return False, "No changes were generated.", ""
        patch = self.build_patch_from_replacements(replacements)
        if not patch.strip():
            return False, "No effective file changes were generated.", ""
        return True, "Patch built successfully", patch

    def build_patch_from_replacements(self, replacements: dict[str, str]) -> str:
        """Create a valid unified diff locally from exact current files."""
        chunks = []
        for relative_path, new_content in replacements.items():
            old_content = self.get_file_content(relative_path)
            if old_content == new_content:
                continue

            old_lines = old_content.splitlines()
            new_lines = new_content.splitlines()

            diff = difflib.unified_diff(
                old_lines,
                new_lines,
                fromfile=f"a/{relative_path}",
                tofile=f"b/{relative_path}",
                lineterm=""
            )
            diff_text = "\n".join(diff)
            if diff_text:
                # Git accepts multiple file diffs reliably when each block
                # has the standard diff --git header.
                chunks.append(
                    f"diff --git a/{relative_path} b/{relative_path}\n"
                    + diff_text
                    + "\n"
                )

        return "".join(chunks)

    def validate_and_apply_replacements(
        self,
        replacements: dict[str, str],
        apply: bool = False
    ) -> tuple[bool, str, str]:
        """Build a local diff, validate it with Git, and optionally apply it."""
        patch = self.build_patch_from_replacements(replacements)
        if not patch.strip():
            return False, "No file changes were generated.", patch

        ok, msg = self.apply_patch(patch, apply=apply)
        return ok, msg, patch

    def apply_patch(self, patch_content: str, apply: bool = True) -> tuple[bool, str]:
        """Validate a unified diff and optionally apply it."""
        # Do not call .strip(): trailing blank/context lines can be meaningful
        # to the final unified-diff hunk. Only ensure the patch ends in LF.
        if not patch_content.endswith("\n"):
            patch_content += "\n"
        patch_file = self.repo_path / ".agent_patch.diff"
        patch_file.write_text(patch_content, encoding="utf-8")

        try:
            # --recount tolerates incorrect LLM hunk counts. Do not use
            # whitespace-ignore flags: patch context should match the checkout.
            check = subprocess.run(
                ["git", "apply", "--check", "--recount", str(patch_file)],
                cwd=self.repo_path,
                capture_output=True,
                text=True
            )
            if check.returncode != 0:
                error = (check.stderr or check.stdout).strip()
                return False, f"Patch validation failed: {error}"

            if not apply:
                return True, "Patch is valid (not applied)"

            result = subprocess.run(
                ["git", "apply", "--recount", str(patch_file)],
                cwd=self.repo_path,
                capture_output=True,
                text=True
            )
            if result.returncode != 0:
                error = (result.stderr or result.stdout).strip()
                return False, f"Patch apply failed: {error}"

            return True, "Patch applied successfully"
        finally:
            patch_file.unlink(missing_ok=True)

    def run_tests(self, timeout: int = 120) -> dict:
        """Run tests in the repository."""
        # Detect test command
        test_cmd = None

        if (self.repo_path / "pytest.ini").exists() or \
           (self.repo_path / "pyproject.toml").exists() or \
           list(self.repo_path.glob("test_*.py")) or \
           list(self.repo_path.glob("*_test.py")):
            test_cmd = ["pytest", "-q", "--tb=short"]

        elif (self.repo_path / "package.json").exists():
            test_cmd = ["npm", "test"]

        elif (self.repo_path / "go.mod").exists():
            test_cmd = ["go", "test", "./..."]

        if not test_cmd:
            return {
                "available": False,
                "passed": False,
                "output": "No test command detected"
            }

        try:
            result = subprocess.run(
                test_cmd,
                cwd=self.repo_path,
                capture_output=True,
                text=True,
                timeout=timeout
            )

            return {
                "available": True,
                "passed": result.returncode == 0,
                "command": " ".join(test_cmd),
                "output": (result.stdout + "\n" + result.stderr)[-5000:]
            }
        except subprocess.TimeoutExpired:
            return {
                "available": True,
                "passed": False,
                "output": f"Tests timed out after {timeout}s"
            }
        except Exception as e:
            return {
                "available": True,
                "passed": False,
                "output": f"Error running tests: {e}"
            }
