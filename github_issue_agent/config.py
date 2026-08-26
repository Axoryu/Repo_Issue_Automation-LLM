"""Configuration management."""

import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()


class Config:
    """Application configuration from environment variables."""

    # GitHub
    GITHUB_TOKEN: str = os.getenv("GITHUB_TOKEN", "")

    # LLM
    LLM_API_KEY: str = os.getenv("LLM_API_KEY", "")
    LLM_BASE_URL: str = os.getenv("LLM_BASE_URL", "https://api.openai.com/v1")
    LLM_MODEL: str = os.getenv("LLM_MODEL", "gpt-4o-mini")

    # Workspace
    WORKSPACE: Path = Path(os.getenv("WORKSPACE", "./workspace")).resolve()

    @classmethod
    def validate(cls) -> list[str]:
        """Validate configuration and return list of missing items."""
        missing = []
        if not cls.GITHUB_TOKEN:
            missing.append("GITHUB_TOKEN")
        if not cls.LLM_API_KEY:
            missing.append("LLM_API_KEY")
        return missing
