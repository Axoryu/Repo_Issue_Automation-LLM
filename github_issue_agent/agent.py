"""Main agent orchestrating the issue-to-fix workflow."""

from pathlib import Path
from datetime import datetime

from .config import Config
from .github_client import GitHubClient, Issue
from .repository import RepositoryAnalyzer
from .llm_client import LLMClient, PatchResult


class IssueAgent:
    """Issue -> code change -> test -> branch/commit/push/PR workflow."""

    def __init__(
        self,
        issue_url: str,
        apply_patch: bool = False,
        create_pr: bool = False,
        max_repair_attempts: int = 2,
    ):
        self.issue_url = issue_url
        self.apply_patch = apply_patch
        self.create_pr = create_pr
        self.max_repair_attempts = max_repair_attempts

        self.github = GitHubClient()
        self.llm = LLMClient()

        self.issue: Issue | None = None
        self.repo_path: Path | None = None
        self.analyzer: RepositoryAnalyzer | None = None
        self.patch_result: PatchResult | None = None
        self.branch_name: str | None = None

    def log(self, step: int, message: str, indent: int = 0):
        prefix = "  " * indent
        print(f"{step}. {prefix}{message}" if step > 0 else f"{prefix}{message}")

    def run(self) -> dict:
        report = {
            "issue_url": self.issue_url,
            "timestamp": datetime.now().isoformat(),
            "success": False,
            "steps": [],
        }

        try:
            # 1. Fetch issue
            self.log(1, "Fetching issue...")
            self.issue = self.github.get_issue(self.issue_url)
            self.log(0, f"#{self.issue.number}: {self.issue.title}", 1)
            report["steps"].append("fetched_issue")

            # 2. Clone/reuse repository
            self.log(2, "Cloning repository...")
            repo_meta = self.github.get_repository(self.issue.owner, self.issue.repo)
            self.repo_path = self.github.clone_repository(
                self.issue.owner, self.issue.repo, Config.WORKSPACE
            )
            self.log(0, f"{self.repo_path}", 1)
            report["default_branch"] = repo_meta.default_branch
            report["steps"].append("cloned_repository")

            # 3. Analyze
            self.log(3, "Analyzing repository...")
            self.analyzer = RepositoryAnalyzer(self.repo_path)
            file_tree = self.analyzer.get_file_tree()
            self.log(0, "Found files", 1)
            report["steps"].append("analyzed_repository")

            # 4. Select files
            self.log(4, "Selecting relevant files...")
            selected_files = self.llm.select_files(
                self.issue.title, self.issue.body, file_tree
            )
            if not selected_files:
                source_files = list(self.analyzer.iter_source_files())
                selected_files = [f.relative_path for f in source_files[:10]]

            self.log(0, f"Files: {', '.join(selected_files)}", 1)
            report["selected_files"] = selected_files
            report["steps"].append("selected_files")

            # 5. Read files
            self.log(5, "Reading file contents...")
            file_contents = {}
            for path in selected_files:
                try:
                    file_contents[path] = self.analyzer.get_file_content(path)
                except Exception as e:
                    self.log(0, f"Warning: {path}: {e}", 1)
            report["steps"].append("read_files")

            # 6. Generate edits
            self.log(6, "Generating fix...")
            self.patch_result = self.llm.generate_patch(
                self.issue.title, self.issue.body, file_contents
            )
            report["steps"].append("generated_patch")

            if not self.patch_result.success:
                repair_error = self.patch_result.root_cause
                repaired = None
                for attempt in range(1, self.max_repair_attempts + 1):
                    self.log(
                        0,
                        f"Repairing structured edits (attempt {attempt}/{self.max_repair_attempts})...",
                        1,
                    )
                    repaired = self.llm.repair_edits(
                        self.issue.title,
                        self.issue.body,
                        file_contents,
                        self.patch_result.edits,
                        repair_error,
                    )
                    if repaired.success:
                        self.patch_result = repaired
                        break
                    repair_error = repaired.root_cause

                if not repaired or not repaired.success:
                    report["error"] = repair_error
                    return report

            self.log(0, f"Root cause: {self.patch_result.root_cause}", 1)
            self.log(0, f"Files to modify: {self.patch_result.files_to_modify}", 1)

            # 7. Build + validate local diff BEFORE modifying files.
            self.log(7, "Validating patch...")
            success, msg, local_patch = self.analyzer.validate_and_build_replacements(
                self.patch_result.replacements
            )
            if not success:
                report["error"] = msg
                return report

            self.patch_result.patch = local_patch

            # Critical safety rule: --apply always creates a non-default branch
            # before any write occurs.
            if self.apply_patch:
                self.log(8, "Creating feature branch...")
                branch_name = f"fix/issue-{self.issue.number}"
                self.github.checkout_base(self.repo_path, repo_meta.default_branch)
                self.github.create_branch(
                    self.repo_path,
                    branch_name,
                    repo_meta.default_branch,
                )
                self.branch_name = branch_name
                report["branch"] = branch_name
                report["steps"].append("created_branch")

            success, msg = self.analyzer.apply_patch(
                local_patch,
                apply=self.apply_patch,
            )
            if not success:
                report["error"] = msg
                return report

            self.log(0, "Patch validated", 1)
            report["steps"].append("validated_patch")

            if not self.apply_patch:
                self.log(8, "Skipping apply (use --apply to create branch and publish changes)", 0)
                report["steps"].append("skipped_apply")
                report["success"] = True
                return report

            self.log(8, "Patch applied to feature branch", 1)
            report["steps"].append("applied_patch")

            # 9. Test after applying.
            self.log(9, "Running tests...")
            test_result = self.analyzer.run_tests()
            report["test_result"] = test_result
            report["steps"].append("ran_tests")

            if test_result["available"]:
                self.log(
                    0,
                    "Tests passed" if test_result["passed"] else "Tests failed",
                    1,
                )
            else:
                self.log(0, "No tests detected", 1)

            # 10. Commit + push feature branch. Never push default branch.
            self.log(10, "Committing changes...")
            commit_sha = self.github.commit_changes(
                self.repo_path,
                f"Fix issue #{self.issue.number}: {self.issue.title}",
            )
            report["commit"] = commit_sha
            report["steps"].append("committed_changes")

            self.log(11, f"Pushing branch {self.branch_name}...")
            self.github.push_branch(self.repo_path, self.branch_name)
            report["steps"].append("pushed_branch")

            # 12. Optional PR.
            if self.create_pr:
                self.log(12, "Creating pull request...")
                test_note = (
                    "Tests passed."
                    if test_result.get("passed")
                    else "Tests were not available or did not pass; review the test output."
                )
                pr_body = (
                    f"AI-generated fix for issue #{self.issue.number}.\n\n"
                    f"Root cause:\n{self.patch_result.root_cause}\n\n"
                    f"Changes:\n{self.patch_result.explanation}\n\n"
                    f"Validation: {test_note}"
                )
                pr_url = self.github.create_pull_request(
                    self.issue.owner,
                    self.issue.repo,
                    self.branch_name,
                    f"Fix: {self.issue.title}",
                    pr_body,
                    self.issue.number,
                )
                report["pr_url"] = pr_url
                self.log(0, f"PR: {pr_url}", 1)
                report["steps"].append("created_pr")

            report["success"] = True

        except Exception as e:
            report["error"] = str(e)
            import traceback
            report["traceback"] = traceback.format_exc()

        return report

    def generate_report(self, report: dict) -> str:
        lines = [
            "=" * 60,
            "GitHub Issue Agent Report",
            "=" * 60,
            f"Issue: {report['issue_url']}",
            f"Time: {report['timestamp']}",
            "",
        ]

        if self.issue:
            lines.extend([f"Title: #{self.issue.number} {self.issue.title}", ""])

        lines.append("Steps completed:")
        for step in report.get("steps", []):
            lines.append(f"  ✓ {step}")

        if report.get("branch"):
            lines.extend(["", f"Branch: {report['branch']}"])
        if report.get("commit"):
            lines.extend(["", f"Commit: {report['commit']}"])
        if report.get("pr_url"):
            lines.extend(["", f"Pull Request: {report['pr_url']}"])

        if report.get("selected_files"):
            lines.extend(["", "Relevant files:"])
            lines.extend([f"  - {f}" for f in report["selected_files"]])

        if self.patch_result and self.patch_result.success:
            lines.extend([
                "",
                "Root Cause:",
                f"  {self.patch_result.root_cause}",
                "",
                "Files to modify:",
                *[f"  - {f}" for f in self.patch_result.files_to_modify],
                "",
                "Patch:",
                self.patch_result.patch,
                "",
                "Explanation:",
                f"  {self.patch_result.explanation}",
            ])

        if report.get("test_result"):
            tr = report["test_result"]
            lines.extend([
                "",
                f"Tests: {'PASSED' if tr.get('passed') else 'FAILED/UNAVAILABLE'}",
                f"  {tr.get('output', '')}",
            ])

        if report.get("error"):
            lines.extend(["", f"Error: {report['error']}"])

        lines.extend([
            "",
            "=" * 60,
            f"Result: {'SUCCESS' if report['success'] else 'FAILED'}",
            "=" * 60,
        ])
        return "\n".join(lines)
