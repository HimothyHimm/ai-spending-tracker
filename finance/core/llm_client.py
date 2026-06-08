"""Azure OpenAI client for transaction categorization and the finance chat
assistant. Stateless; degrades gracefully so the app runs offline (categorizer
falls back to keyword rules; chat returns a friendly notice).
"""

from __future__ import annotations

import json
from typing import List, Optional

from config import settings


class LLMClient:
    def __init__(self) -> None:
        self._client = None
        self._enabled = False
        self._setup()

    def _setup(self) -> None:
        if not settings.azure_openai_configured():
            return
        try:
            from openai import AzureOpenAI
        except ImportError:
            return
        try:
            self._client = AzureOpenAI(
                azure_endpoint=settings.AZURE_OPENAI_ENDPOINT,
                api_key=settings.AZURE_OPENAI_API_KEY,
                api_version=settings.AZURE_OPENAI_API_VERSION,
            )
            self._enabled = True
        except Exception:
            self._client = None

    @property
    def enabled(self) -> bool:
        return self._enabled

    def classify(self, text: str, categories: List[str], amount=None) -> Optional[str]:
        if not self._enabled:
            return None
        hint = ""
        if amount is not None:
            hint = f" This is {'money received' if amount > 0 else 'money spent'}."
        system = (
            "You categorize personal bank transactions. "
            f"Choose exactly one category from: {', '.join(categories)}." + hint +
            " Reply with ONLY the category word."
        )
        try:
            resp = self._client.chat.completions.create(
                model=settings.AZURE_OPENAI_CHAT_DEPLOYMENT,
                messages=[{"role": "system", "content": system},
                          {"role": "user", "content": text}],
                max_tokens=10, temperature=0,
            )
            raw = (resp.choices[0].message.content or "").strip().lower()
        except Exception:
            return None
        for c in categories:
            if c in raw:
                return c
        return None

    def classify_batch(self, descriptions: List[str], categories: List[str]) -> Optional[List[str]]:
        if not self._enabled or not descriptions:
            return None
        numbered = "\n".join(f"{i + 1}. {d}" for i, d in enumerate(descriptions))
        system = (
            "You categorize personal bank transactions. For EACH numbered transaction, "
            f"choose exactly one category from: {', '.join(categories)}. "
            "Reply with ONLY a JSON array of lowercase category strings, in the same order, "
            "one per transaction, nothing else."
        )
        try:
            resp = self._client.chat.completions.create(
                model=settings.AZURE_OPENAI_CHAT_DEPLOYMENT,
                messages=[{"role": "system", "content": system},
                          {"role": "user", "content": numbered}],
                max_tokens=8 * len(descriptions) + 60, temperature=0,
            )
            raw = (resp.choices[0].message.content or "").strip()
        except Exception:
            return None
        if "[" in raw and "]" in raw:
            raw = raw[raw.index("["): raw.rindex("]") + 1]
        try:
            arr = json.loads(raw)
        except Exception:
            return None
        if not isinstance(arr, list) or len(arr) != len(descriptions):
            return None
        return [str(x).strip().lower() for x in arr]

    def chat(self, question: str, context: str) -> str:
        if not self._enabled:
            return ("AI chat needs an Azure OpenAI key in your .env. Your dashboard, "
                    "categories, and budgets all still work without it.")
        system = (
            "You are a friendly, practical personal-finance assistant. Answer using ONLY the "
            "financial summary provided. Be concise and specific, use the actual numbers, and "
            "when useful add one realistic, encouraging tip. All amounts are in USD. If the "
            "summary doesn't contain the answer, say so plainly."
        )
        user = f"Financial summary:\n{context}\n\nQuestion: {question}"
        try:
            resp = self._client.chat.completions.create(
                model=settings.AZURE_OPENAI_CHAT_DEPLOYMENT,
                messages=[{"role": "system", "content": system},
                          {"role": "user", "content": user}],
                max_tokens=settings.LLM_MAX_TOKENS, temperature=settings.LLM_TEMPERATURE,
            )
            return resp.choices[0].message.content or ""
        except Exception as exc:
            return f"Couldn't reach the AI service right now ({exc})."
