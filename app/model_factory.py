"""AWS Bedrock model factory. No local/demo model is silently substituted."""
from __future__ import annotations

import os
from strands.models import BedrockModel


def build_model():
    provider = os.getenv("HIOP_MODEL_PROVIDER", "bedrock").lower()
    if provider != "bedrock":
        raise RuntimeError("Only the AWS Bedrock model provider is enabled for this deployment")
    model_id = os.getenv("HIOP_BEDROCK_MODEL_ID", "").strip()
    if not model_id:
        raise RuntimeError("HIOP_BEDROCK_MODEL_ID must identify the approved Bedrock model")
    region = os.getenv("AWS_REGION", "us-east-1")
    return BedrockModel(
        model_id=model_id,
        region_name=region,
        temperature=float(os.getenv("HIOP_MODEL_TEMPERATURE", "0.1")),
        max_tokens=int(os.getenv("HIOP_MODEL_MAX_TOKENS", "2048")),
    )
