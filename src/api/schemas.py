"""Request/response schemas for the API."""

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field


class ModelConfig(BaseModel):
    """A model registration. Set ``endpoint_url`` to call any HTTP endpoint;
    leave it empty to use the built-in OpenAI/Anthropic SDK connectors."""
    model_id: str
    provider: str
    model_name: str
    model_family: Optional[str] = None
    active_flag: bool = True
    endpoint_url: Optional[str] = None
    http_method: Literal['POST', 'PUT'] = 'POST'
    auth_type: Literal['bearer', 'api_key', 'x_api_key', 'none'] = 'bearer'
    auth_env_var: Optional[str] = Field(None, description='Name of the env var that holds the API key')
    request_format: Literal['openai_compatible', 'anthropic_compatible', 'custom_json'] = 'openai_compatible'
    request_template: Optional[str] = Field(None, description='JSON body for custom_json; supports {{prompt}}, {{model}}')
    response_text_path: Optional[str] = None
    usage_input_path: Optional[str] = None
    usage_output_path: Optional[str] = None
    usage_total_path: Optional[str] = None
    context_window: Optional[int] = None
    timeout_seconds: int = 60
    retry_count: int = 2
    pricing_input_per_1k: float = 0
    pricing_output_per_1k: float = 0


class ModelRef(BaseModel):
    """Reference to an already-registered model."""
    model_id: str


class PromptInput(BaseModel):
    prompt_text: str
    task_type: Optional[str] = None
    expected_output: Optional[str] = None


class BenchmarkRequest(BaseModel):
    name: str
    prompts: List[PromptInput] = Field(min_length=1)
    models: List[ModelConfig | ModelRef] = Field(min_length=1)
    task_type: str = 'general'


class RecommendationRequest(BaseModel):
    run_id: str
    weights: Optional[Dict[str, float]] = None


class TestModelRequest(BaseModel):
    prompt_text: str = 'Reply with the single word: pong'
