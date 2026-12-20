"""Unified intelligence gateway - Gemini integration for VidGen."""
from __future__ import annotations

import logging
from pathlib import Path

from google import genai
from google.genai import types

from vidgen.config import settings

log = logging.getLogger(__name__)


class IntelligenceGateway:
    """Unified gateway to Google Gemini models for creative intelligence."""
    
    def __init__(self, budget, location: str | None = None, root: Path | None = None):
        self.budget = budget
        self.location = location or settings.PROMO_GEMINI_LOCATION
        self.root = root or Path("out/intelligence")
        self.root.mkdir(parents=True, exist_ok=True)
        self.client = self._create_client()
    
    def _create_client(self):
        """Create Vertex AI Gemini client."""
        return genai.Client(
            vertexai=True,
            project=settings.GOOGLE_CLOUD_PROJECT,
            location=self.location,
            http_options=types.HttpOptions(
                timeout=60000,
                retry_options=types.HttpRetryOptions(attempts=1)
            ),
        )
    
    def generate_text(self, prompt: str, system: str | None = None, 
                     temperature: float = 0.7) -> str:
        """Generate text using Gemini."""
        config = types.GenerateContentConfig(
            temperature=temperature,
            max_output_tokens=8192,
        )
        
        if system:
            config.system_instruction = system
        
        response = self.client.models.generate_content(
            model=settings.PROMO_GEMINI_MODEL,
            contents=prompt,
            config=config,
        )
        
        return response.text or ""
    
    def generate_structured(self, prompt: str, schema: type, 
                          operation: str = "generation") -> dict:
        """Generate structured output using Gemini with schema validation."""
        from vidgen.utils.gemini_schema import simplify_schema_for_gemini, parse_gemini_response
        
        json_schema = simplify_schema_for_gemini(schema.model_json_schema())
        
        config = types.GenerateContentConfig(
            response_mime_type="application/json",
            response_json_schema=json_schema,
            max_output_tokens=6144,
            temperature=0.3,
        )
        
        response = self.client.models.generate_content(
            model=settings.PROMO_GEMINI_MODEL,
            contents=prompt,
            config=config,
        )
        
        # Parse and validate
        result = parse_gemini_response(response.text, schema, allow_repair=True)
        return result.model_dump()
