"""LLM client for code analysis and structured code edits."""

import re
import json
from dataclasses import dataclass, field
from typing import Optional

from openai import OpenAI

from .config import Config


@dataclass
class PatchResult:
    root_cause: str = ""
    files_to_modify: list[str] = field(default_factory=list)
    patch: str = ""
    explanation: str = ""
    success: bool = False
    replacements: dict[str, str] = field(default_factory=dict)
    edits: list[dict] = field(default_factory=list)


class LLMClient:
    """LLM client using an OpenAI-compatible API."""

    def __init__(self, api_key: Optional[str] = None, base_url: Optional[str] = None, model: Optional[str] = None):
        self.api_key = api_key or Config.LLM_API_KEY
        self.base_url = base_url or Config.LLM_BASE_URL
        self.model = model or Config.LLM_MODEL
        if not self.api_key:
            raise ValueError("LLM_API_KEY not set")
        self.client = OpenAI(api_key=self.api_key, base_url=self.base_url)

    def _call(self, user_prompt: str, system_prompt: str = "") -> str:
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": user_prompt})
        response = self.client.chat.completions.create(
            model=self.model,
            messages=messages,
            temperature=0.2,
            max_tokens=8000,
        )
        return response.choices[0].message.content or ""

    def select_files(self, issue_title: str, issue_body: str, file_tree: str, max_files: int = 8) -> list[str]:
        prompt = f"""Issue: {issue_title}

{issue_body or "No description"}

File tree:
{file_tree}

Return ONLY a JSON array of the most relevant file paths to fix this issue."""
        try:
            response = self._call(prompt, "Return only a JSON array of file paths.")
            match = re.search(r'\[.*?\]', response, re.DOTALL)
            if match:
                files = json.loads(match.group(0))
                return [f for f in files if isinstance(f, str)][:max_files]
        except Exception as e:
            print(f"  Warning: File selection failed: {e}")
        return []

    def generate_patch(self, issue_title: str, issue_body: str, file_contents: dict[str, str]) -> PatchResult:
        """Ask the model for exact search/replace edits.

        Python applies the edits to the authoritative checkout and generates
        the unified diff. The model never writes diff hunks.
        """
        files_str = "\n".join(
            f"\n===FILE: {path}===\n{content}\n===END FILE===\n"
            for path, content in file_contents.items()
        )
        issue_desc = f"{issue_title}\n{issue_body}" if issue_body else issue_title

        prompt = f"""Fix this GitHub issue.

ISSUE:
{issue_desc[:5000]}

AUTHORITATIVE FILES:
{files_str}

Return JSON only:
{{
  "root_cause": "brief technical explanation",
  "explanation": "brief explanation",
  "edits": [
    {{
      "file": "exact/path",
      "old": "EXACT text copied verbatim from the current file",
      "new": "replacement text"
    }}
  ]
}}

STRICT EDIT RULES:
- Each `old` string MUST be copied character-for-character from the supplied file.
- Keep `old` snippets small: usually 1-15 lines.
- Each `old` snippet must occur exactly once in its file.
- `new` contains only the replacement for that exact snippet.
- Do not output unified diffs.
- Do not output complete files.
- Do not use placeholders such as ..., [unchanged], [truncated], or ellipses.
- Do not change unrelated code.
- For a new block, include the smallest stable existing anchor as `old`.
- Use the exact file path shown above.
"""
        edits = []
        try:
            response = self._call(
                prompt,
                "You are a senior software engineer. Return valid JSON only. Exact source text matters."
            )
            data = self._parse_json(response)
            edits = data.get("edits", [])
            if not isinstance(edits, list):
                raise ValueError("'edits' must be an array")

            replacements = self._convert_edits(file_contents, edits)
            files = list(replacements.keys())
            return PatchResult(
                root_cause=str(data.get("root_cause") or f"Fix for: {issue_title}"),
                files_to_modify=files,
                explanation=str(data.get("explanation") or "Generated exact search/replace edits."),
                success=True,
                replacements=replacements,
                edits=edits,
            )
        except Exception as e:
            return PatchResult(
                root_cause=f"Generation error: {e}",
                explanation=str(e),
                edits=edits,
            )

    def repair_edits(
        self,
        issue_title: str,
        issue_body: str,
        file_contents: dict[str, str],
        edits: list[dict],
        error: str,
    ) -> PatchResult:
        """Repair edits that could not be applied exactly."""
        files_str = "\n".join(
            f"\n===FILE: {path}===\n{content}\n===END FILE===\n"
            for path, content in file_contents.items()
        )
        prompt = f"""Fix the structured edits for this issue.

ISSUE:
{issue_title}
{issue_body or ""}

ERROR APPLYING PREVIOUS EDITS:
{error}

CURRENT FILES:
{files_str}

PREVIOUS EDITS:
{json.dumps(edits, ensure_ascii=False, indent=2)}

Return JSON only:
{{
  "root_cause": "brief technical explanation",
  "explanation": "brief explanation",
  "edits": [
    {{
      "file": "exact/path",
      "old": "EXACT text copied verbatim from CURRENT FILE",
      "new": "replacement text"
    }}
  ]
}}

Every `old` value must occur exactly once in the current file. Do not use diffs, placeholders, or ellipses.
"""
        try:
            response = self._call(
                prompt,
                "Return valid JSON only. Fix the exact source matching problem."
            )
            data = self._parse_json(response)
            new_edits = data.get("edits", [])
            replacements = self._convert_edits(file_contents, new_edits)
            return PatchResult(
                root_cause=str(data.get("root_cause") or f"Repaired fix for: {issue_title}"),
                files_to_modify=list(replacements.keys()),
                explanation=str(data.get("explanation") or "Repaired exact edits."),
                success=True,
                replacements=replacements,
                edits=new_edits,
            )
        except Exception as e:
            return PatchResult(
                root_cause=f"Repair error: {e}",
                explanation=str(e),
                edits=[],
            )

    def _convert_edits(self, file_contents: dict[str, str], edits: list) -> dict[str, str]:
        if not edits:
            raise ValueError("LLM returned no edits")

        working = dict(file_contents)
        for i, edit in enumerate(edits):
            if not isinstance(edit, dict):
                raise ValueError(f"Edit {i + 1} is not an object")
            path = edit.get("file")
            old = edit.get("old")
            new = edit.get("new")
            if not all(isinstance(x, str) for x in (path, old, new)):
                raise ValueError(f"Edit {i + 1} has invalid file/old/new fields")
            if path not in working:
                raise ValueError(f"Edit {i + 1} targets unselected file: {path}")
            if not old:
                raise ValueError(f"Edit {i + 1} has an empty old string")
            if self._looks_placeholder(old) or self._looks_placeholder(new):
                raise ValueError(f"Edit {i + 1} contains placeholder text")
            count = working[path].count(old)
            if count != 1:
                raise ValueError(
                    f"Edit {i + 1} for {path} matched {count} times; expected exactly 1"
                )
            working[path] = working[path].replace(old, new, 1)

        return {
            path: content
            for path, content in working.items()
            if content != file_contents[path]
        }

    @staticmethod
    def _looks_placeholder(text: str) -> bool:
        low = text.lower()
        return any(x in low for x in (
            "[truncated]", "[unchanged]", "[...]", "/* unchanged */",
            "// unchanged", "<!-- unchanged -->"
        ))

    @staticmethod
    def _parse_json(response: str) -> dict:
        text = response.strip()
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
        text = re.sub(r"\s*```$", "", text)
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            match = re.search(r"\{.*\}", text, re.DOTALL)
            if not match:
                raise
            return json.loads(match.group(0))

    # Backwards-compatible shim.
    def repair_patch(self, *args, **kwargs) -> PatchResult:
        return PatchResult(
            root_cause="Unified-diff repair is disabled in this version.",
            explanation="Use structured edit repair instead.",
            success=False,
        )
