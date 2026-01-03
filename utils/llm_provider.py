"""
LLM Provider utility for handling multiple AI model providers with fallback logic.
Supports Gemini models with retry and fallback mechanisms.
"""

import asyncio
import os
import base64
import hashlib
from typing import List, Literal
from google import genai
from config import settings
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.backends import default_backend

# LLM Model configurations
GEMINI_MODELS = [
    "gemini-2.5-flash",
    'gemini-3-flash-preview',
]

# Combined model list with priority order
LLM_MODELS = GEMINI_MODELS

# Retry configuration
LLM_MAX_RETRIES = 3
LLM_INITIAL_RETRY_DELAY = 2  # seconds


def decrypt_api_key(encrypted_key: str) -> str:
    """Decrypt the API key using AES-256-CBC (matching Next.js)"""
    if not settings.encryption_key or ":" not in encrypted_key:
        return encrypted_key

    try:
        # Ensure the key is exactly 32 bytes for aes-256-cbc (matching Next.js SHA-256 hashing)
        key = hashlib.sha256(settings.encryption_key.encode()).digest()

        iv_hex, auth_tag_hex = encrypted_key.split(":")
        iv = bytes.fromhex(iv_hex)
        encrypted_data = bytes.fromhex(auth_tag_hex)

        cipher = Cipher(
            algorithms.AES(key),
            modes.CBC(iv),
            backend=default_backend()
        )
        decryptor = cipher.decryptor()
        decrypted_padded = decryptor.update(
            encrypted_data) + decryptor.finalize()

        # Remove PKCS7 padding
        padding_len = decrypted_padded[-1]
        return decrypted_padded[:-padding_len].decode()
    except Exception as e:
        print(f"Decryption failed: {e}")
        return encrypted_key


class LLMProviderError(Exception):
    """Raised when all LLM providers fail"""
    pass


def get_gemini_client(api_key: str) -> genai.Client:
    """Get or create Gemini client"""
    key = api_key
    if key and ":" in key:
        key = decrypt_api_key(key)
    return genai.Client(api_key=key)


def _get_provider_from_model(model_id: str) -> Literal["gemini"]:
    """Determine which provider to use for a given model"""
    if model_id in GEMINI_MODELS:
        return "gemini"
    else:
        raise ValueError(f"Unknown model: {model_id}")


async def call_llm(prompt: str, api_key: str, model_id: str = None) -> str:
    """
    Call an LLM model with retry logic and fallback to other models.

    Args:
        prompt: The prompt to send to the LLM
        api_key: The user's API key
        model_id: Optional specific model to start with. If None, tries all models in order.

    Returns:
        The LLM response text

    Raises:
        LLMProviderError: If all models fail with detailed error report
    """
    models_to_try = [model_id] if model_id else LLM_MODELS
    error_report = []

    for current_model in models_to_try:
        provider = _get_provider_from_model(current_model)
        model_errors = []

        for attempt in range(LLM_MAX_RETRIES):
            try:
                print(
                    f"Calling {current_model} (attempt {attempt + 1}/{LLM_MAX_RETRIES})")

                if provider == "gemini":
                    response = await call_gemini(prompt, api_key, current_model)
                else:
                    raise LLMProviderError(f"Unsupported provider: {provider}")

                return response

            except Exception as error:
                error_msg = f"Attempt {attempt + 1}: {str(error)}"
                model_errors.append(error_msg)

                if attempt < LLM_MAX_RETRIES - 1:
                    wait_time = LLM_INITIAL_RETRY_DELAY * (2 ** attempt)
                    print(
                        f"Error with {current_model}: {error}. Retrying in {wait_time}s")
                    await asyncio.sleep(wait_time)
                else:
                    print(
                        f"Failed with {current_model} after {LLM_MAX_RETRIES} attempts: {error}")

        # Add this model's errors to the report
        error_report.append({
            "model": current_model,
            "provider": provider,
            "errors": model_errors
        })

    # All models failed - compile detailed error report
    error_details = "\n\n".join(
        f"[{report['provider'].upper()}] {report['model']}:\n  " +
        "\n  ".join(report['errors'])
        for report in error_report
    )

    error_msg = f"All LLM providers failed after {LLM_MAX_RETRIES} retries each:\n\n{error_details}"
    print(error_msg)
    raise LLMProviderError(error_msg)


async def call_gemini(prompt: str, api_key: str, model_id: str) -> str:
    """
    Call Gemini API synchronously (wrapped for async context).

    Args:
        prompt: The prompt to send
        api_key: The user's API key
        model_id: The Gemini model ID to use

    Returns:
        The model response text
    """
    client = get_gemini_client(api_key)

    response = client.models.generate_content(
        model=model_id,
        contents=prompt
    )

    text = response.text or ""
    return text.strip()


async def call_llm_with_fallback(prompt: str, api_key: str, model_id: str = None, fallback_fn=None) -> str:
    """
    Call an LLM model with fallback to a simple function if all providers fail.

    Args:
        prompt: The prompt to send to the LLM
        api_key: The user's API key
        model_id: Optional specific model to start with
        fallback_fn: Optional async function to call if all LLM providers fail.
                     Should accept no arguments and return a string.

    Returns:
        The LLM response text, or fallback response if provided

    Raises:
        LLMProviderError: If all models fail and no fallback provided
    """
    try:
        return await call_llm(prompt, api_key, model_id)
    except LLMProviderError as e:
        if fallback_fn:
            print(f"LLM failed, using fallback: {e}")
            return await fallback_fn() if asyncio.iscoroutinefunction(fallback_fn) else fallback_fn()
        raise
