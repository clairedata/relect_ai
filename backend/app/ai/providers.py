"""Pydantic v2 output schemas and LLM provider implementations (cell & interview level)."""

import json
import re
from collections import Counter
from typing import ClassVar, Literal, Protocol

import httpx
from pydantic import BaseModel, Field

from app.ai.privacy import PrivacyGuardProvider
from app.ai.prompts import (
    GLOBAL_COMMAND_SYSTEM_PROMPT,
    INTERVIEW_COHERENCE_SYSTEM_PROMPT,
    SYSTEM_PROMPT,
    InterviewCoherencePromptItem,
    VerbatimPromptItem,
    build_batch_user_prompt,
    build_global_command_prompt,
    build_interview_coherence_prompt,
)
from app.core.config import Settings


class AIItemAnalysis(BaseModel):
    """Strict Pydantic v2 contract for each AI verbatim evaluation."""

    item_id: int
    status: Literal["CLEAN", "ORTHO_FIX", "SEMANTIC_ANOMALY"]
    proposed_text: str | None = None
    reason: str = Field(default="", max_length=500)
    confidence: float = Field(default=0.85, ge=0.0, le=1.0)


class AIBatchResponse(BaseModel):
    """Strict Pydantic v2 envelope returned by the LLM."""

    results: list[AIItemAnalysis]


class InterviewCellFix(BaseModel):
    """Optional cell-level semantic fix suggested by cross-question global analysis."""

    question: str
    proposed_text: str
    reason: str = Field(default="", max_length=500)


class InterviewCoherenceAnalysis(BaseModel):
    """Strict Pydantic v2 contract for global cross-question interview coherence."""

    interview_id: int
    global_status: Literal["OK", "WARNING", "INCOHERENT"]
    summary: str = Field(default="", max_length=1000)
    confidence: float = Field(default=0.85, ge=0.0, le=1.0)
    cell_fixes: list[InterviewCellFix] = Field(default_factory=list)


class InterviewCoherenceBatchResponse(BaseModel):
    """Strict Pydantic v2 envelope for interview coherence batch results."""

    results: list[InterviewCoherenceAnalysis]


class LLMProviderError(RuntimeError):
    """Raised on transient or fatal LLM API errors."""

    def __init__(
        self, message: str, retryable: bool = True, retry_after: float | None = None
    ) -> None:
        super().__init__(message)
        self.retryable = retryable
        # Seconds the provider asked us to wait (HTTP 429 quota), if it said so
        self.retry_after = retry_after


def _retry_after_seconds(resp: httpx.Response) -> float | None:
    """Wait requested by the API: Retry-After header or Google RetryInfo.retryDelay ("57s")."""
    header = resp.headers.get("retry-after")
    if header:
        try:
            return float(header)
        except ValueError:
            pass
    try:
        details = resp.json().get("error", {}).get("details", [])
    except (ValueError, AttributeError):
        return None
    for det in details if isinstance(details, list) else []:
        delay = det.get("retryDelay") if isinstance(det, dict) else None
        if isinstance(delay, str) and delay.endswith("s"):
            try:
                return float(delay[:-1])
            except ValueError:
                return None
    return None


class LLMProvider(Protocol):
    async def analyze_batch(
        self,
        question_shortcut: str,
        question_label: str,
        items: list[VerbatimPromptItem],
        custom_prompt: str | None = None,
    ) -> AIBatchResponse: ...

    async def analyze_interview_coherence_batch(
        self,
        interviews: list[InterviewCoherencePromptItem],
        custom_prompt: str | None = None,
    ) -> InterviewCoherenceBatchResponse: ...

    async def apply_global_instruction(
        self,
        instruction: str,
        items: list[dict],
    ) -> AIBatchResponse: ...


class MockLLMProvider:
    """Deterministic local French analyzer for testing without external API calls."""

    _KEYBOARD_MASH_RE = re.compile(
        r"\b(azerty|qsdfgh|wxcvbn|fghjklm|asdf|xxx+|zzz+)\b|^\d{5,}$",
        re.IGNORECASE,
    )
    _PHONE_LIKE_RE = re.compile(r"^\+?\d[\d\s.\-]{7,18}\d$")
    _NUMERIC_FIELD_HINTS = (
        "seed",
        "tel",
        "tél",
        "phone",
        "portable",
        "mobile",
        "gsm",
        "fax",
        "siret",
        "siren",
        "codepostal",
        "postal",
        "cp",
        "idask",
        "date",
        "numéro",
        "numero",
    )
    _CLOSED_ECHO_VALUES = frozenset({"satisfait", "très satisfait", "insatisfait", "moyen"})
    _TYPO_MAP: ClassVar[dict[str, str]] = {
        "clien": "client",
        "tres": "très",
        "delais": "délais",
        "son ": "sont ",
        "long.": "longs.",
        "Ameliorer": "Améliorer",
        "bcp": "beaucoup",
        "tarif ": "tarifs ",
        "a utiliser": "à utiliser",
        "gros exportations": "grosses exportations",
        "chere.": "chère.",
    }
    _NONSENSE_TOKENS = ("banane rouge vélo",)

    async def analyze_batch(
        self,
        question_shortcut: str,
        question_label: str,
        items: list[VerbatimPromptItem],
        custom_prompt: str | None = None,
    ) -> AIBatchResponse:
        q_ctx = f"{question_shortcut} {question_label}".lower()
        is_numeric_field = any(hint in q_ctx for hint in self._NUMERIC_FIELD_HINTS)

        results: list[AIItemAnalysis] = []
        for item in items:
            raw = item.raw_text.strip()
            lowered = raw.lower()
            digits_only = re.sub(r"[\s.\-+()]", "", raw)
            looks_like_phone = bool(self._PHONE_LIKE_RE.match(raw)) and 8 <= len(digits_only) <= 15

            if self._KEYBOARD_MASH_RE.search(raw) and not (
                looks_like_phone or (is_numeric_field and digits_only.isdigit())
            ):
                results.append(
                    AIItemAnalysis(
                        item_id=item.item_id,
                        status="SEMANTIC_ANOMALY",
                        proposed_text=None,
                        reason="Charabia clavier ou suite numérique aléatoire",
                        confidence=0.97,
                    )
                )
                continue

            if lowered in self._CLOSED_ECHO_VALUES:
                results.append(
                    AIItemAnalysis(
                        item_id=item.item_id,
                        status="SEMANTIC_ANOMALY",
                        proposed_text=None,
                        reason="Répétition d'une modalité fermée sans précision ouverte",
                        confidence=0.91,
                    )
                )
                continue

            if any(tok in lowered for tok in self._NONSENSE_TOKENS):
                results.append(
                    AIItemAnalysis(
                        item_id=item.item_id,
                        status="SEMANTIC_ANOMALY",
                        proposed_text=None,
                        reason=f"Réponse hors-sujet par rapport à la question ({question_shortcut})",
                        confidence=0.93,
                    )
                )
                continue

            corrected = item.raw_text
            for wrong, right in self._TYPO_MAP.items():
                if wrong in corrected:
                    corrected = corrected.replace(wrong, right)

            if corrected != item.raw_text:
                results.append(
                    AIItemAnalysis(
                        item_id=item.item_id,
                        status="ORTHO_FIX",
                        proposed_text=corrected,
                        reason="Correction orthographique/accentuation sans reformulation",
                        confidence=0.94,
                    )
                )
            else:
                results.append(
                    AIItemAnalysis(
                        item_id=item.item_id,
                        status="CLEAN",
                        proposed_text=item.raw_text,
                        reason="Aucune faute détectée, sens cohérent",
                        confidence=0.96,
                    )
                )

        return AIBatchResponse(results=results)

    async def analyze_interview_coherence_batch(
        self,
        interviews: list[InterviewCoherencePromptItem],
        custom_prompt: str | None = None,
    ) -> InterviewCoherenceBatchResponse:
        results: list[InterviewCoherenceAnalysis] = []
        for iv in interviews:
            anomalies = [a for a in iv.answers if a.ai_status == "SEMANTIC_ANOMALY"]
            non_trivial = [
                a.text.strip().lower()
                for a in iv.answers
                if len(a.text.strip()) >= 8 and "seed" not in a.question.lower()
            ]
            dup_texts = [txt for txt, cnt in Counter(non_trivial).items() if cnt >= 2]

            if len(anomalies) >= 2:
                qs = ", ".join(a.question for a in anomalies[:3])
                results.append(
                    InterviewCoherenceAnalysis(
                        interview_id=iv.interview_id,
                        global_status="INCOHERENT",
                        summary=f"Plusieurs anomalies sémantiques cumulées sur : {qs}.",
                        confidence=0.93,
                    )
                )
            elif dup_texts:
                results.append(
                    InterviewCoherenceAnalysis(
                        interview_id=iv.interview_id,
                        global_status="WARNING",
                        summary="Texte identique recopié sur plusieurs questions distinctes de l'interview.",
                        confidence=0.88,
                    )
                )
            elif len(anomalies) == 1:
                results.append(
                    InterviewCoherenceAnalysis(
                        interview_id=iv.interview_id,
                        global_status="WARNING",
                        summary=f"Anomalie isolée à vérifier sur {anomalies[0].question}.",
                        confidence=0.84,
                    )
                )
            else:
                results.append(
                    InterviewCoherenceAnalysis(
                        interview_id=iv.interview_id,
                        global_status="OK",
                        summary="Réponses globalement cohérentes entre les questions.",
                        confidence=0.95,
                    )
                )

        return InterviewCoherenceBatchResponse(results=results)

    async def apply_global_instruction(
        self,
        instruction: str,
        items: list[dict],
    ) -> AIBatchResponse:
        """Deterministic fallback for global prompt instructions in mock mode."""
        results: list[AIItemAnalysis] = []
        low_instr = instruction.lower()
        mark_clean = any(
            tok in low_instr
            for tok in (
                "clean",
                "valide",
                "correct",
                "pas une anomalie",
                "pas d'anomalie",
                "ignorer anomalie",
            )
        )
        code_match = re.search(r"(code\s*\d+[^,\.]*)", instruction, re.IGNORECASE)
        code_tag = f"→ [{code_match.group(1).strip()}]" if code_match else ""
        replace_match = re.search(
            r"remplace[r]?\s+[\"«']?([^\"»']+?)[\"»']?\s+par\s+[\"«']?([^\"»'\n]+?)[\"»']?$",
            instruction.strip(),
            re.IGNORECASE,
        )
        keywords = [
            w.lower()
            for w in re.findall(r"[A-Za-zÀ-ÿ]{4,}", instruction)
            if w.lower()
            not in {
                "tous",
                "toutes",
                "dans",
                "pour",
                "avec",
                "recoder",
                "synonymes",
                "modifier",
                "clean",
                "valide",
                "valides",
                "correct",
                "corrects",
                "correcte",
                "anomalie",
                "anomalies",
            }
        ]
        for it in items:
            txt = str(it.get("text") or "")
            raw_txt = str(it.get("raw_text") or txt)
            low = txt.lower()
            new_txt: str | None = None

            if mark_clean:
                results.append(
                    AIItemAnalysis(
                        item_id=int(it["item_id"]),
                        status="CLEAN",
                        proposed_text=raw_txt,
                        reason=f"Validé selon consigne : {instruction[:120]}",
                        confidence=0.96,
                    )
                )
                continue

            if replace_match:
                src, dst = replace_match.group(1).strip(), replace_match.group(2).strip()
                if src and src.lower() in low:
                    new_txt = re.sub(re.escape(src), dst, txt, flags=re.IGNORECASE)
            elif code_tag and (not keywords or any(kw in low for kw in keywords)):
                new_txt = txt if code_tag in txt else f"{txt}\n{code_tag}".strip()
            elif "majuscule" in instruction.lower() and txt and txt[0].islower():
                new_txt = txt[0].upper() + txt[1:]
            elif not code_tag and (not keywords or any(kw in low for kw in keywords)):
                tag = f"→ [IA : {instruction.strip()[:48]}]"
                new_txt = txt if tag in txt else f"{txt}\n{tag}".strip()

            if new_txt is not None and new_txt != txt:
                results.append(
                    AIItemAnalysis(
                        item_id=int(it["item_id"]),
                        status="ORTHO_FIX",
                        proposed_text=new_txt,
                        reason=f"Instruction globale : {instruction[:120]}",
                        confidence=0.94,
                    )
                )
        return AIBatchResponse(results=results)


def _extract_json_object(raw_content: str) -> dict:
    """Parse JSON safely, stripping optional markdown code fences if a model adds them."""
    cleaned = raw_content.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return json.loads(cleaned)


class OpenAICompatibleProvider:
    """Async provider for OpenAI API or local OpenAI-compatible servers (Ollama, vLLM)."""

    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str,
        timeout_seconds: float,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds

    async def _post_json(self, system_prompt: str, user_prompt: str) -> dict:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        body = {
            "model": self.model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }

        timeout = httpx.Timeout(self.timeout_seconds, connect=15.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            try:
                resp = await client.post(
                    f"{self.base_url}/chat/completions", headers=headers, json=body
                )
            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                detail = f"{type(exc).__name__}: {exc}".rstrip(": ")
                raise LLMProviderError(f"Network/timeout error: {detail}", retryable=True) from exc

        if resp.status_code in (429, 500, 502, 503, 504):
            raise LLMProviderError(
                f"Transient LLM HTTP {resp.status_code}: {resp.text[:250]}",
                retryable=True,
                retry_after=_retry_after_seconds(resp),
            )
        if resp.status_code >= 400:
            raise LLMProviderError(
                f"Fatal LLM HTTP {resp.status_code}: {resp.text[:250]}", retryable=False
            )

        data = resp.json()
        content = data["choices"][0]["message"]["content"]
        return _extract_json_object(content)

    async def analyze_batch(
        self,
        question_shortcut: str,
        question_label: str,
        items: list[VerbatimPromptItem],
        custom_prompt: str | None = None,
    ) -> AIBatchResponse:
        parsed = await self._post_json(
            SYSTEM_PROMPT,
            build_batch_user_prompt(
                question_shortcut, question_label, items, custom_prompt=custom_prompt
            ),
        )
        return AIBatchResponse.model_validate(parsed)

    async def analyze_interview_coherence_batch(
        self,
        interviews: list[InterviewCoherencePromptItem],
        custom_prompt: str | None = None,
    ) -> InterviewCoherenceBatchResponse:
        parsed = await self._post_json(
            INTERVIEW_COHERENCE_SYSTEM_PROMPT,
            build_interview_coherence_prompt(interviews, custom_prompt=custom_prompt),
        )
        return InterviewCoherenceBatchResponse.model_validate(parsed)

    async def apply_global_instruction(
        self,
        instruction: str,
        items: list[dict],
    ) -> AIBatchResponse:
        parsed = await self._post_json(
            GLOBAL_COMMAND_SYSTEM_PROMPT,
            build_global_command_prompt(instruction, items),
        )
        return AIBatchResponse.model_validate(parsed)


def _gemini_text(data: dict) -> str:
    """Text of the first Gemini candidate; blocked or empty answers become LLMProviderError."""
    block = (data.get("promptFeedback") or {}).get("blockReason")
    if block:
        raise LLMProviderError(f"Gemini a bloqué la requête ({block})", retryable=False)
    candidates = data.get("candidates") or []
    if not candidates:
        raise LLMProviderError("Gemini n'a renvoyé aucune réponse", retryable=True)
    candidate = candidates[0]
    parts = (candidate.get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    if not text.strip():
        reason = candidate.get("finishReason", "inconnue")
        raise LLMProviderError(
            f"Réponse Gemini vide (raison : {reason})",
            retryable=reason not in ("SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT"),
        )
    if candidate.get("finishReason") == "MAX_TOKENS":
        raise LLMProviderError("Réponse Gemini tronquée (MAX_TOKENS)", retryable=True)
    return text


class GeminiProvider:
    """Async provider for Google Gemini generateContent REST API with strict JSON output."""

    def __init__(self, api_key: str, model: str, timeout_seconds: float) -> None:
        if not api_key:
            raise ValueError("LLM_API_KEY is required for Gemini provider")
        self.api_key = api_key
        self.model = model
        self.timeout_seconds = timeout_seconds

    async def _post_json(self, system_prompt: str, user_prompt: str) -> dict:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        )
        body = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": 0.1,
                "responseMimeType": "application/json",
            },
        }

        timeout = httpx.Timeout(self.timeout_seconds, connect=15.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            try:
                # Key sent as header (never in the URL, which may end up in logs/proxies)
                resp = await client.post(url, json=body, headers={"x-goog-api-key": self.api_key})
            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                detail = f"{type(exc).__name__}: {exc}".rstrip(": ")
                raise LLMProviderError(
                    f"Gemini network/timeout error: {detail}", retryable=True
                ) from exc

        if resp.status_code in (429, 500, 502, 503, 504):
            raise LLMProviderError(
                f"Transient Gemini HTTP {resp.status_code}: {resp.text[:250]}",
                retryable=True,
                retry_after=_retry_after_seconds(resp),
            )
        if resp.status_code >= 400:
            raise LLMProviderError(
                f"Fatal Gemini HTTP {resp.status_code}: {resp.text[:250]}", retryable=False
            )

        return _extract_json_object(_gemini_text(resp.json()))

    async def analyze_batch(
        self,
        question_shortcut: str,
        question_label: str,
        items: list[VerbatimPromptItem],
        custom_prompt: str | None = None,
    ) -> AIBatchResponse:
        parsed = await self._post_json(
            SYSTEM_PROMPT,
            build_batch_user_prompt(
                question_shortcut, question_label, items, custom_prompt=custom_prompt
            ),
        )
        return AIBatchResponse.model_validate(parsed)

    async def analyze_interview_coherence_batch(
        self,
        interviews: list[InterviewCoherencePromptItem],
        custom_prompt: str | None = None,
    ) -> InterviewCoherenceBatchResponse:
        parsed = await self._post_json(
            INTERVIEW_COHERENCE_SYSTEM_PROMPT,
            build_interview_coherence_prompt(interviews, custom_prompt=custom_prompt),
        )
        return InterviewCoherenceBatchResponse.model_validate(parsed)

    async def apply_global_instruction(
        self,
        instruction: str,
        items: list[dict],
    ) -> AIBatchResponse:
        parsed = await self._post_json(
            GLOBAL_COMMAND_SYSTEM_PROMPT,
            build_global_command_prompt(instruction, items),
        )
        return AIBatchResponse.model_validate(parsed)


def build_llm_provider(settings: Settings) -> LLMProvider:
    """Instantiate the configured LLM provider (external ones wrapped by the privacy guard)."""
    if settings.llm_provider == "mock":
        return MockLLMProvider()
    return PrivacyGuardProvider(_build_external_provider(settings))


def _build_external_provider(settings: Settings) -> LLMProvider:
    if settings.llm_provider == "openai":
        if not settings.llm_api_key:
            raise ValueError("LLM_API_KEY is required when LLM_PROVIDER=openai")
        model = settings.llm_model
        if not model or model.startswith("gemini"):
            model = "gpt-4o-mini"
        return OpenAICompatibleProvider(
            api_key=settings.llm_api_key,
            model=model,
            base_url=settings.llm_base_url or "https://api.openai.com/v1",
            timeout_seconds=settings.llm_timeout_seconds,
        )
    if settings.llm_provider == "openai_compatible":
        return OpenAICompatibleProvider(
            api_key=settings.llm_api_key,
            model=settings.llm_model,
            base_url=settings.llm_base_url or "http://127.0.0.1:11434/v1",
            timeout_seconds=settings.llm_timeout_seconds,
        )
    if settings.llm_provider == "gemini":
        api_key = settings.gemini_key
        if not api_key:
            raise ValueError("GEMINI_API_KEY is required when LLM_PROVIDER=gemini")
        return GeminiProvider(
            api_key=api_key,
            model=settings.active_llm_model,
            timeout_seconds=settings.llm_timeout_seconds,
        )
    raise ValueError(f"Unsupported LLM provider: {settings.llm_provider}")
