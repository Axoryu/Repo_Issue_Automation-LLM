"""GitHub API and Git operations."""

import re
import subprocess
from dataclasses import dataclass
from typing import Optional

from github import Github, GithubException

from .config import Config


@dataclass
class Issue:
    """GitHub issue data."""
    url: str
    owner: str
    repo: str
    number: int
    title: str
    body: str


@dataclass
class Repository:
    """Repository metadata."""
    owner: str
    name: str
    full_name: str
    default_branch: str
    language: Optional[str]


def parse_issue_url(url: str) -> tuple[str, str, int]:
    """Parse a GitHub issue URL into owner, repo, and issue number."""
    url = url.strip()
    url = re.sub(r"^https?://", "", url)
    match = re.match(r"^github\.com/([^/]+)/([^/]+)/(?:issues|pull)/(\d+)$", url)
    if not match:
        raise ValueError(
            f"Invalid GitHub issue URL: {url}\n"
            "Expected: https://github.com/OWNER/REPO/issues/NUMBER"
        )
    owner, repo, number = match.groups()
    return owner, repo, int(number)


class GitHubClient:
    """GitHub API client plus safe Git branch/commit/push operations."""

    def __init__(self, token: Optional[str] = None):
        self.token = token or Config.GITHUB_TOKEN
        self.client = Github(self.token) if self.token else None

    def get_issue(self, url: str) -> Issue:
        owner, repo, number = parse_issue_url(url)
        try:
            repo_obj = self.client.get_repo(f"{owner}/{repo}")
            issue_obj = repo_obj.get_issue(number)
            return Issue(
                url=url,
                owner=owner,
                repo=repo,
                number=number,
                title=issue_obj.title,
                body=issue_obj.body or "",
            )
        except GithubException as e:
            raise RuntimeError(f"Failed to fetch issue: {e}") from e

    def get_repository(self, owner: str, repo: str) -> Repository:
        try:
            repo_obj = self.client.get_repo(f"{owner}/{repo}")
            return Repository(
                owner=owner,
                name=repo,
                full_name=repo_obj.full_name,
                default_branch=repo_obj.default_branch,
                language=repo_obj.language,
            )
        except GithubException as e:
            raise RuntimeError(f"Failed to fetch repository: {e}") from e

    def clone_repository(self, owner: str, repo: str, target_dir) -> "Path":
        from pathlib import Path

        target_dir = Path(target_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        repo_path = target_dir / repo

        if repo_path.exists():
            # Reuse an existing checkout only if it is a real Git repository.
            if not (repo_path / ".git").exists():
                raise RuntimeError(
                    f"Workspace path exists but is not a Git repository: {repo_path}"
                )
            print(f"  Repository already exists at {repo_path}")
            return repo_path

        clone_url = f"https://x-access-token:{self.token}@github.com/{owner}/{repo}.git"
        result = subprocess.run(
            ["git", "clone", clone_url, str(repo_path)],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            raise RuntimeError(f"Failed to clone repository: {result.stderr.strip()}")
        return repo_path

    @staticmethod
    def _run_git(repo_path, args: list[str], check: bool = True) -> subprocess.CompletedProcess:
        result = subprocess.run(
            ["git", *args],
            cwd=repo_path,
            capture_output=True,
            text=True,
        )
        if check and result.returncode != 0:
            detail = (result.stderr or result.stdout).strip()
            raise RuntimeError(f"git {' '.join(args)} failed: {detail}")
        return result

    def ensure_clean_checkout(self, repo_path) -> None:
        """Refuse to overwrite user changes in a reused workspace."""
        result = self._run_git(repo_path, ["status", "--porcelain"])
        if result.stdout.strip():
            raise RuntimeError(
                "Repository workspace has uncommitted changes. "
                "Refusing to overwrite them. Use a clean workspace or remove "
                "the stale workspace checkout."
            )

    def checkout_base(self, repo_path, default_branch: str) -> None:
        """Update local default branch to origin/default safely."""
        self.ensure_clean_checkout(repo_path)
        self._run_git(repo_path, ["fetch", "origin", default_branch])

        # Ensure we are not carrying a previous agent branch into a new run.
        self._run_git(repo_path, ["checkout", default_branch])

        # Align the local base with the remote branch.
        self._run_git(
            repo_path,
            ["reset", "--hard", f"origin/{default_branch}"],
        )

    def create_branch(self, repo_path, branch_name: str, default_branch: str) -> None:
        """Create the agent branch from the current remote default branch."""
        if branch_name in {"main", "master"}:
            raise RuntimeError("Refusing to use a protected/default branch.")

        existing = self._run_git(
            repo_path,
            ["branch", "--list", branch_name],
            check=False,
        )
        if existing.stdout.strip():
            raise RuntimeError(
                f"Local branch already exists: {branch_name}. "
                "Use a fresh workspace for another run."
            )

        remote = self._run_git(
            repo_path,
            ["ls-remote", "--heads", "origin", branch_name],
            check=False,
        )
        if remote.stdout.strip():
            raise RuntimeError(
                f"Remote branch already exists: {branch_name}. "
                "Use a fresh workspace or choose a different issue branch."
            )

        self._run_git(
            repo_path,
            ["checkout", "-b", branch_name, f"origin/{default_branch}"],
        )

    def current_branch(self, repo_path) -> str:
        result = self._run_git(repo_path, ["branch", "--show-current"])
        return result.stdout.strip()

    def commit_changes(self, repo_path, message: str) -> str:
        """Stage and commit all changes; return commit SHA."""
        self._run_git(repo_path, ["add", "-A"])

        staged = self._run_git(repo_path, ["diff", "--cached", "--quiet"], check=False)
        if staged.returncode == 0:
            raise RuntimeError("No changes to commit.")

        self._run_git(repo_path, ["commit", "-m", message])
        result = self._run_git(repo_path, ["rev-parse", "HEAD"])
        return result.stdout.strip()

    def push_branch(self, repo_path, branch_name: str) -> None:
        """Push the feature branch and set upstream."""
        self._run_git(
            repo_path,
            ["push", "--set-upstream", "origin", branch_name],
        )

    def create_pull_request(
        self,
        owner: str,
        repo: str,
        branch: str,
        title: str,
        body: str,
        issue_number: Optional[int] = None,
    ) -> str:
        try:
            repo_obj = self.client.get_repo(f"{owner}/{repo}")
            if issue_number:
                body += f"\n\nCloses #{issue_number}"
            pr = repo_obj.create_pull(
                title=title,
                body=body,
                head=branch,
                base=repo_obj.default_branch,
            )
            return pr.html_url
        except GithubException as e:
            raise RuntimeError(f"Failed to create PR: {e}") from e
