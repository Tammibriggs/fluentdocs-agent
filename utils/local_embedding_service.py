"""
Local embedding service using ONNX Runtime.
Generates embeddings without needing a separate embedding server.
"""

import os
import logging
import numpy as np
from typing import List
from transformers import AutoTokenizer
import onnxruntime as ort
from huggingface_hub import hf_hub_download

logger = logging.getLogger(__name__)

# Global variables for model and tokenizer
_session = None
_tokenizer = None
_model_name = None


def initialize_embedding_service(model_name: str = "sentence-transformers/all-MiniLM-L6-v2"):
    """
    Initialize the embedding service by loading the model and tokenizer.

    Args:
        model_name: HuggingFace model name to use for embeddings

    Raises:
        Exception: If model loading fails
    """
    global _session, _tokenizer, _model_name

    if _session is not None:
        logger.info(
            f"Embedding service already initialized with {_model_name}")
        return

    _model_name = model_name
    logger.info(f"Initializing embedding service with model: {model_name}")

    try:
        # Download ONNX model
        model_path = hf_hub_download(
            repo_id=model_name,
            filename="onnx/model.onnx"
        )

        # Initialize ONNX Runtime session with CPU execution provider
        _session = ort.InferenceSession(
            model_path,
            providers=["CPUExecutionProvider"]
        )

        # Load tokenizer
        _tokenizer = AutoTokenizer.from_pretrained(model_name)

        logger.info(f"✓ Embedding service initialized successfully")
    except Exception as e:
        logger.error(f"Failed to initialize embedding service: {str(e)}")
        raise


def _ensure_initialized():
    """Ensure the embedding service is initialized"""
    if _session is None or _tokenizer is None:
        initialize_embedding_service()


def generate_embeddings(texts: List[str]) -> List[List[float]]:
    """
    Generate embeddings for multiple texts.

    Args:
        texts: List of text strings to embed

    Returns:
        List of embedding vectors (each is a list of floats)

    Raises:
        ValueError: If texts list is empty or generation fails
    """
    if not texts:
        raise ValueError("texts list cannot be empty")

    _ensure_initialized()

    try:
        logger.info(f"Generating embeddings for {len(texts)} text(s)")

        # Tokenize inputs
        encoded = _tokenizer(
            texts,
            padding=True,
            truncation=True,
            return_tensors="np",
            max_length=512
        )

        # Run inference
        outputs = _session.run(
            None,
            {
                "input_ids": encoded["input_ids"].astype(np.int64),
                "attention_mask": encoded["attention_mask"].astype(np.int64),
                "token_type_ids": encoded.get("token_type_ids", np.zeros_like(encoded["input_ids"])).astype(np.int64),
            }
        )

        # Extract embeddings (usually last_hidden_state)
        embeddings = outputs[0]

        # Mean pooling
        attention_mask = encoded["attention_mask"]
        mask_expanded = np.expand_dims(attention_mask, -1)
        sum_embeddings = np.sum(embeddings * mask_expanded, axis=1)
        sum_mask = np.sum(mask_expanded, axis=1)
        mean_embeddings = sum_embeddings / sum_mask

        logger.info(
            f"✓ Successfully generated {len(mean_embeddings)} embedding(s)")

        return mean_embeddings.tolist()
    except Exception as e:
        logger.error(f"Error generating embeddings: {str(e)}")
        raise


def get_embedding_service_info() -> dict:
    """
    Get information about the embedding service.

    Returns:
        Dictionary with service information
    """
    _ensure_initialized()
    return {
        "status": "healthy",
        "model": _model_name,
        "embedding_dimension": 384 if "MiniLM" in _model_name else 768
    }
