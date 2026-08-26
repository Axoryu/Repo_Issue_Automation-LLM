"""Command-line interface for the GitHub Issue Agent."""

import argparse
import sys
import json

from .config import Config
from .agent import IssueAgent


def main():
    parser = argparse.ArgumentParser(
        description="AI agent that analyzes GitHub issues and generates fixes",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Analyze an issue (dry-run)
  python -m github_issue_agent --issue https://github.com/OWNER/REPO/issues/123

  # Apply on a feature branch, test, commit, and push
  python -m github_issue_agent --issue https://github.com/OWNER/REPO/issues/123 --apply

  # Same workflow plus create a pull request
  python -m github_issue_agent --issue https://github.com/OWNER/REPO/issues/123 --apply --pr
"""
    )

    parser.add_argument(
        "--issue",
        required=True,
        help="GitHub issue URL"
    )

    parser.add_argument(
        "--apply",
        action="store_true",
        help="Create a feature branch, apply the fix, run tests, commit, and push the branch"
    )

    parser.add_argument(
        "--pr",
        action="store_true",
        help="Create a pull request after the pushed feature branch exists (requires --apply)"
    )

    parser.add_argument(
        "--output",
        choices=["report", "json", "patch"],
        default="report",
        help="Output format"
    )

    parser.add_argument(
        "--max-repairs",
        type=int,
        default=2,
        help="Max test repair attempts"
    )

    args = parser.parse_args()

    # Validate
    if args.pr and not args.apply:
        print("Error: --pr requires --apply")
        sys.exit(1)

    # Check config
    missing = Config.validate()
    if missing:
        print(f"Error: Missing config: {', '.join(missing)}")
        print("Create a .env file (see .env.example)")
        sys.exit(1)

    # Run agent
    agent = IssueAgent(
        issue_url=args.issue,
        apply_patch=args.apply,
        create_pr=args.pr,
        max_repair_attempts=args.max_repairs
    )

    report = agent.run()

    # Output
    if args.output == "json":
        # Remove non-serializable fields
        report.pop("traceback", None)
        print(json.dumps(report, indent=2, default=str))
    elif args.output == "patch":
        if agent.patch_result and agent.patch_result.patch:
            print(agent.patch_result.patch)
        else:
            print("No patch generated")
    else:
        print()
        print(agent.generate_report(report))

    sys.exit(0 if report["success"] else 1)


if __name__ == "__main__":
    main()
