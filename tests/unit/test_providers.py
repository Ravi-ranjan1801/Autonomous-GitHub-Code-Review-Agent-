from unittest.mock import MagicMock, patch

import pytest

from providers.base import LLMProvider
from providers.content import extract_text_content
from providers.factory import LLMFactory
from providers.litellm import LiteLLMProvider
from providers.models import LiteLLMModel


class TestLLMProviderBase:
    def test_cannot_instantiate_abstract(self) -> None:
        with pytest.raises(TypeError):
            LLMProvider()  # type: ignore[abstract]


class TestLiteLLMModel:
    def test_enum_values(self) -> None:
        assert LiteLLMModel.OPENROUTER_FREE == "openrouter/nvidia/nemotron-3.5-lightning:free"
        assert LiteLLMModel.GLM_5_1 == "openai/glm-5.1"

    def test_str_conversion(self) -> None:
        assert str(LiteLLMModel.OPENROUTER_FREE) == "openrouter/nvidia/nemotron-3.5-lightning:free"


class TestTextContentExtraction:
    def test_extracts_only_text_blocks(self) -> None:
        content = [
            {"type": "thinking", "thinking": "not part of the JSON"},
            {"type": "text", "text": '{"issues":'},
            {"type": "image", "text": "ignored"},
            {"type": "text", "text": "[]}"},
        ]
        assert extract_text_content(content) == '{"issues":[]}'

    def test_preserves_string_content(self) -> None:
        assert extract_text_content("plain response") == "plain response"


class TestLLMFactory:
    @patch("providers.factory.LiteLLMProvider")
    def test_create_returns_provider(self, mock_litellm_cls: object) -> None:
        # LiteLLMProvider.__init__ would fail without env vars,
        # so we patch the class to avoid real initialization.
        mock_instance = object()
        mock_litellm_cls.return_value = mock_instance
        provider = LLMFactory.create(model=LiteLLMModel.OPENROUTER_FREE)
        assert provider is mock_instance

    @patch("providers.factory.LiteLLMProvider")
    def test_create_with_string_model(self, mock_litellm_cls: object) -> None:
        mock_instance = object()
        mock_litellm_cls.return_value = mock_instance
        provider = LLMFactory.create(model="openrouter/nvidia/nemotron-3.5-lightning:free")
        assert provider is mock_instance

    @patch("providers.factory.LiteLLMProvider")
    def test_create_passes_temperature(self, mock_litellm_cls: object) -> None:
        mock_instance = object()
        mock_litellm_cls.return_value = mock_instance
        LLMFactory.create(model=LiteLLMModel.OPENROUTER_FREE, temperature=0.9)
        mock_litellm_cls.assert_called_once_with(model=LiteLLMModel.OPENROUTER_FREE, temperature=0.9)

    @patch("providers.litellm.ChatLiteLLM")
    @patch("providers.litellm.settings")
    def test_litellm_provider_passes_api_credentials(
        self, mock_settings: object, mock_chat_litellm: object
    ) -> None:
        mock_settings.litellm_api_key = "test-api-key"
        mock_settings.litellm_api_base = "https://openrouter.ai/api/v1"

        LiteLLMProvider()

        mock_chat_litellm.assert_called_once_with(
            api_key="test-api-key",
            api_base="https://openrouter.ai/api/v1",
            temperature=0.6,
            model=LiteLLMModel.OPENROUTER_FREE,
            model_kwargs={"reasoning": {"effort": "none"}},
        )

    def test_litellm_chat_extracts_only_text_blocks(self) -> None:
        mock_client = MagicMock()
        mock_client.invoke.return_value.content = [
            {"type": "thinking", "thinking": "not part of the JSON"},
            {"type": "text", "text": '{"ok":'},
            {"type": "text", "text": "true}"},
        ]
        with (
            patch("providers.litellm.settings") as mock_settings,
            patch("providers.litellm.ChatLiteLLM", return_value=mock_client),
            patch("providers.litellm._rate_limiter.acquire"),
        ):
            mock_settings.litellm_api_key = "test-api-key"
            mock_settings.litellm_api_base = "https://openrouter.ai/api/v1"
            provider = LiteLLMProvider()

            assert provider.chat("Return JSON") == '{"ok":true}'
