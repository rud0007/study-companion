import logging
from typing import Any, Optional, Tuple
from google import genai
from google.genai import types
from app.config import GEMINI_API_KEY, GEMINI_MODELS, GEMINI_EMBED_MODEL

logger = logging.getLogger(__name__)


def get_client() -> genai.Client:
    if not GEMINI_API_KEY or GEMINI_API_KEY == "YOUR_GEMINI_API_KEY":
        raise RuntimeError("GEMINI_API_KEY is not set in backend/.env")
    return genai.Client(api_key=GEMINI_API_KEY)


def generate_with_fallback(
    contents: Any,
    system_instruction: Optional[str] = None,
    response_mime_type: Optional[str] = None,
    temperature: float = 0.2,
    models: Optional[list[str]] = None,
) -> Tuple[str, str]:
    """
    Calls Gemini models in order. If a model fails due to high load (503),
    rate limit (429), or unavailability, automatically falls back to the next model.
    Returns (response_text, model_used).
    """
    client = get_client()
    model_chain = models or GEMINI_MODELS
    last_error = None

    config_kwargs: dict[str, Any] = {"temperature": temperature}
    if system_instruction:
        config_kwargs["system_instruction"] = system_instruction
    if response_mime_type:
        config_kwargs["response_mime_type"] = response_mime_type

    config = types.GenerateContentConfig(**config_kwargs)

    for model_name in model_chain:
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=contents,
                config=config,
            )
            return (response.text or "").strip(), model_name
        except Exception as exc:
            last_error = exc
            logger.warning("Model %s failed (%s). Trying next fallback...", model_name, exc)
            continue

    raise RuntimeError(f"All Gemini fallback models failed. Last error: {last_error}")


def embed_texts(texts: list[str]) -> list[list[float]]:
    client = get_client()
    result = client.models.embed_content(
        model=GEMINI_EMBED_MODEL,
        contents=texts,
    )
    return [emb.values for emb in result.embeddings]
