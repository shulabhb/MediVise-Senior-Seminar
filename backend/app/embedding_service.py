import os
import httpx
import logging
from typing import List

logger = logging.getLogger(__name__)

EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "nomic-embed-text")
EMBEDDING_BASE_URL = os.getenv("LLM_BASE_URL", "http://127.0.0.1:11434")

async def embed_text(text: str) -> List[float]:
    """
    Get a single embedding vector for the given text using Ollama embeddings.
    """
    if not text or not text.strip():
        return []

    async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=5.0)) as client:
        resp = await client.post(
            f"{EMBEDDING_BASE_URL}/api/embeddings",
            json={
                "model": EMBEDDING_MODEL,
                "prompt": text,
            },
        )
        if resp.status_code != 200:
             logger.error(f"Embedding error {resp.status_code}: {resp.text}")
             
             # Fallback: Try /api/embed (newer Ollama versions)
             if resp.status_code == 404:
                 logger.info("Trying fallback endpoint /api/embed...")
                 resp = await client.post(
                    f"{EMBEDDING_BASE_URL}/api/embed",
                    json={
                        "model": EMBEDDING_MODEL,
                        "input": text,
                    },
                )
                 if resp.status_code != 200:
                     logger.error(f"Fallback Embedding error {resp.status_code}: {resp.text}")
                 
                 resp.raise_for_status()
                 data = resp.json()
                 # /api/embed returns "embeddings": [[...]] (batch) or "embedding": [...]?
                 # It returns "embeddings": [[float, ...]] for batch, or "embeddings" for single?
                 # Docs say: "embeddings": [[0.1, ...]]
                 embeddings = data.get("embeddings", [])
                 if embeddings and len(embeddings) > 0:
                     return embeddings[0]
                 return []

        resp.raise_for_status()
        data = resp.json()
        # Expecting something like {"embedding": [float, float, ...]}
        return data.get("embedding", [])

