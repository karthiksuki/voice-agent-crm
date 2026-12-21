"""Production entry point: ``uvicorn crm_agent.app:default_app --factory``."""

from fastapi import FastAPI

from .config import Settings
from .espo_driver import EspoDriver
from .llm import GeminiLLM
from .server import create_app


def default_app() -> FastAPI:
    settings = Settings.from_env()
    return create_app(
        settings,
        llm_factory=GeminiLLM,
        crm_factory=lambda: EspoDriver(headless=settings.headless),
    )
