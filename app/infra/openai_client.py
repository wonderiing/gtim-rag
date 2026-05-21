from functools import lru_cache

from langsmith.wrappers import wrap_openai
from openai import AsyncOpenAI, OpenAI

from app.core.config import settings


@lru_cache(maxsize=1)
def get_openai_client() -> OpenAI:
    return wrap_openai(OpenAI(api_key=settings.OPENAI_API_KEY))


@lru_cache(maxsize=1)
def get_async_openai_client() -> AsyncOpenAI:
    return wrap_openai(AsyncOpenAI(api_key=settings.OPENAI_API_KEY))
