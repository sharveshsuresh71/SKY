"""AI explanations behind a provider interface.

Rules: the model only sees evidence stored for the issue, the output is labelled
as an explanation, and nothing here applies a fix. The template provider needs
no key and is always available, so the feature works without a model."""

import json

import httpx

from app.config import settings

SYSTEM = (
    "You explain website problems to site owners. Use ONLY the evidence provided. "
    "Do not invent URLs, numbers or causes. Never say that a fix was applied or verified. "
    "Explain the impact, the likely cause, and a concrete next step in under 150 words."
)


def _prompt(issue: dict) -> str:
    return SYSTEM + "\n\nIssue:\n" + json.dumps(issue, default=str, indent=2)


class TemplateProvider:
    name = "template"

    def explain(self, issue: dict) -> str:
        ev = issue.get("evidence") or {}
        facts = "; ".join(f"{k}: {v}" for k, v in ev.items() if v not in (None, "", [])) or "no extra evidence recorded"
        return (
            f"{issue['title']} ({issue['severity']} severity). {issue.get('detail', '')} "
            f"Evidence recorded by SKY: {facts}. Suggested next step: {issue.get('recommended_fix', '')}"
        ).strip()


class GroqProvider:
    name = "groq"

    def explain(self, issue: dict) -> str:
        if not settings.groq_api_key:
            return TemplateProvider().explain(issue)
        r = httpx.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {settings.groq_api_key}"},
            json={"model": settings.groq_model, "temperature": 0.2,
                  "messages": [{"role": "system", "content": SYSTEM},
                               {"role": "user", "content": json.dumps(issue, default=str)}]},
            timeout=20,
        )
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"].strip()


class GeminiProvider:
    name = "gemini"

    def explain(self, issue: dict) -> str:
        if not settings.gemini_api_key:
            return TemplateProvider().explain(issue)
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{settings.gemini_model}:generateContent"
        r = httpx.post(url, params={"key": settings.gemini_api_key},
                       json={"contents": [{"parts": [{"text": _prompt(issue)}]}]}, timeout=20)
        r.raise_for_status()
        return r.json()["candidates"][0]["content"]["parts"][0]["text"].strip()


def get_provider():
    return {"groq": GroqProvider, "gemini": GeminiProvider}.get(settings.ai_provider, TemplateProvider)()
