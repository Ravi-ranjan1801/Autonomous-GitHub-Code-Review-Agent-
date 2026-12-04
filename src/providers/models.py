from enum import StrEnum


class LiteLLMModel(StrEnum):
    OPENROUTER_FREE = "openrouter/nvidia/nemotron-3.5-lightning:free"
    GLM_5_1 = "openai/glm-5.1"
    KIMI_K_2_5 = "openai/kimi-k2.5"
