"""Connectors module for LLM providers."""

from typing import Any, Dict

from .base import BaseConnector, ModelResponse
from .http_connector import EndpointConfigError, GenericHTTPConnector
from .openai_connector import OpenAIConnector
from .anthropic_connector import AnthropicConnector


class ConnectorFactory:
    """Creates connectors: generic HTTP for endpoint configs, SDK connectors otherwise."""

    _connectors = {
        'openai': OpenAIConnector,
        'anthropic': AnthropicConnector,
    }

    @classmethod
    def register(cls, provider_name: str, connector_class: type):
        """Register an SDK-style connector class for a provider name."""
        cls._connectors[provider_name.lower()] = connector_class

    @classmethod
    def get_connector(cls, provider: str, **kwargs) -> BaseConnector:
        """Get an SDK connector instance for the specified provider."""
        connector_class = cls._connectors.get(provider.lower())
        if not connector_class:
            raise ValueError(
                f"Unknown provider: {provider}. Set endpoint_url to call it as a generic HTTP endpoint."
            )
        return connector_class(**kwargs)

    @classmethod
    def for_model(cls, config: Dict[str, Any]) -> BaseConnector:
        """Pick the connector for a model config (a ``Model`` row as a dict)."""
        if config.get('endpoint_url'):
            return GenericHTTPConnector(config)
        return cls.get_connector(config.get('provider') or '')

    @classmethod
    def list_providers(cls) -> list:
        """List providers with a built-in SDK connector."""
        return list(cls._connectors.keys())


__all__ = [
    'BaseConnector',
    'ModelResponse',
    'GenericHTTPConnector',
    'EndpointConfigError',
    'OpenAIConnector',
    'AnthropicConnector',
    'ConnectorFactory',
]
