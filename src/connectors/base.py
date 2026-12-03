"""Base connector interface for LLM providers."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Optional


@dataclass
class ModelResponse:
    """Normalized response from any LLM provider."""
    response_text: str
    input_tokens: int
    output_tokens: int
    total_tokens: int
    latency_ms: float
    model_name: str
    provider: str
    status: str = 'success'
    error_message: Optional[str] = None
    raw_response: Optional[Dict[str, Any]] = None
    tokens_estimated: bool = False
    finish_reason: Optional[str] = None
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    @classmethod
    def error(cls, model_name: str, provider: str, message: str, latency_ms: float = 0.0) -> 'ModelResponse':
        return cls(
            response_text='', input_tokens=0, output_tokens=0, total_tokens=0,
            latency_ms=latency_ms, model_name=model_name, provider=provider,
            status='error', error_message=message,
        )

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for storage."""
        return {
            'response_text': self.response_text,
            'input_tokens': self.input_tokens,
            'output_tokens': self.output_tokens,
            'total_tokens': self.total_tokens,
            'tokens_estimated': self.tokens_estimated,
            'latency_ms': self.latency_ms,
            'model_name': self.model_name,
            'provider': self.provider,
            'status': self.status,
            'error_message': self.error_message,
            'finish_reason': self.finish_reason,
            'timestamp': self.timestamp.isoformat() if self.timestamp else None,
        }


class BaseConnector(ABC):
    """Abstract base class for all LLM provider connectors."""

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Return the provider name."""

    @abstractmethod
    async def generate(
        self,
        prompt: str,
        model: str,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        **kwargs,
    ) -> ModelResponse:
        """Generate a response. Must not raise for provider errors: return ``ModelResponse.error``."""
