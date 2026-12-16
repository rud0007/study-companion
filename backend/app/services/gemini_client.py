import time
from google import genai
from google.genai import types
from app.config import GEMINI_API_KEY, GEMINI_MODELS, GEMINI_EMBED_MODEL

client = genai.Client(
    api_key=GEMINI_API_KEY,
    http_options=types.HttpOptions(timeout=60_000),
)

_MODEL_COOLDOWN_UNTIL: dict[str, float] = {}


def get_client():
    return client


def _get_available_models() -> list[str]:
    now = time.time()
    available = [m for m in GEMINI_MODELS if _MODEL_COOLDOWN_UNTIL.get(m, 0) <= now]
    return available if available else list(GEMINI_MODELS)


def get_active_model_status() -> dict:
    now = time.time()
    available = _get_available_models()
    cooling = {
        m: round(until - now)
        for m, until in _MODEL_COOLDOWN_UNTIL.items()
        if until > now
    }
    return {
        "primary_model": available[0] if available else GEMINI_MODELS[0],
        "fallback_chain": GEMINI_MODELS,
        "cooling_down": cooling,
    }


def generate_with_fallback(
    contents,
    config=None,
    temperature: float | None = None,
    response_mime_type: str | None = None,
    system_instruction: str | None = None,
    max_output_tokens: int | None = None,
):
    base_kwargs = {}
    if temperature is not None:
        base_kwargs["temperature"] = temperature
    if response_mime_type is not None:
        base_kwargs["response_mime_type"] = response_mime_type
    if system_instruction is not None:
        base_kwargs["system_instruction"] = system_instruction
    if max_output_tokens is not None:
        base_kwargs["max_output_tokens"] = max_output_tokens

    if config is None:
        base_config = types.GenerateContentConfig(**base_kwargs) if base_kwargs else None
    elif isinstance(config, types.GenerateContentConfig):
        base_config = config.model_copy(update=base_kwargs) if base_kwargs else config
    else:
        base_config = config

    last_error = None
    for model_name in _get_available_models():
        try:
            call_config = base_config
            if "lite" not in model_name.lower() and "2.5-pro" not in model_name.lower():
                if call_config is None:
                    call_config = types.GenerateContentConfig(
                        thinking_config=types.ThinkingConfig(thinking_budget=0)
                    )
                elif isinstance(call_config, types.GenerateContentConfig) and call_config.thinking_config is None:
                    call_config = call_config.model_copy(
                        update={"thinking_config": types.ThinkingConfig(thinking_budget=0)}
                    )

            res = client.models.generate_content(
                model=model_name,
                contents=contents,
                config=call_config,
            )
            return (res.text or ""), model_name
        except Exception as e:
            err_str = str(e)
            last_error = e
            if "thinking" in err_str.lower() or "400" in err_str:
                try:
                    retry_cfg = None if "gemma" in model_name.lower() else base_config
                    res = client.models.generate_content(
                        model=model_name,
                        contents=contents,
                        config=retry_cfg,
                    )
                    return (res.text or ""), model_name
                except Exception as e2:
                    err_str = str(e2)
                    last_error = e2

            if "404" in err_str or "NOT_FOUND" in err_str or "429" in err_str or "RESOURCE_EXHAUSTED" in err_str:
                cooldown = 3600
            elif "503" in err_str or "UNAVAILABLE" in err_str:
                cooldown = 30
            else:
                cooldown = 60

            _MODEL_COOLDOWN_UNTIL[model_name] = time.time() + cooldown
            print(f"Model {model_name} failed ({err_str[:120]}). Cooling down {cooldown}s...")
            continue

    raise RuntimeError(f"All Gemini models failed. Last error: {last_error}")


def embed_text(text: str) -> list[float]:
    res = client.models.embed_content(
        model=GEMINI_EMBED_MODEL,
        contents=text,
    )
    return list(res.embeddings[0].values)


def embed_texts(texts: list[str]) -> list[list[float]]:
    if not texts:
        return []
    all_embeddings: list[list[float]] = []
    for i in range(0, len(texts), 100):
        batch = texts[i : i + 100]
        res = client.models.embed_content(
            model=GEMINI_EMBED_MODEL,
            contents=batch,
        )
        all_embeddings.extend(list(e.values) for e in res.embeddings)
    return all_embeddings


embed_texts_batch = embed_texts
