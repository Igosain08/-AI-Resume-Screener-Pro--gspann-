"""Fast, low-CPU OpenAI embeddings for small instances (e.g. Render's free 0.1 CPU).

LangChain's OpenAIEmbeddings sends batches one after another and round-trips
every vector through pydantic as Python floats, which costs ~1 ms of CPU per
chunk (about 20 s for 1,000 resumes on a 0.1 CPU instance). This class:
  * asks for base64 output and decodes it straight into float32 numpy arrays,
  * sends several batches in parallel to hide network latency,
  * reports progress so the UI can show a progress bar.
"""
import sys
sys.dont_write_bytecode = True

import base64
import json
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, List, Optional

import numpy as np
from langchain_core.embeddings import Embeddings


class FastOpenAIEmbeddings(Embeddings):
    def __init__(self, api_key: str, model: str = "text-embedding-3-small",
                 dimensions: Optional[int] = 512, batch_size: int = 256,
                 max_workers: int = 4, timeout: float = 60, max_retries: int = 2):
        from openai import OpenAI

        self._client = OpenAI(api_key=api_key, timeout=timeout, max_retries=max_retries)
        self.model = model
        self.dimensions = dimensions
        self.batch_size = batch_size
        self.max_workers = max_workers
        # Optional callback(done_texts, total_texts), set by the caller for a progress bar
        self.progress_callback: Optional[Callable[[int, int], None]] = None

    def _embed_batch(self, texts: List[str]) -> np.ndarray:
        kwargs = {"model": self.model, "input": texts, "encoding_format": "base64"}
        if self.dimensions:
            kwargs["dimensions"] = self.dimensions
        # Raw response: skip the SDK's per-float pydantic parsing entirely
        raw = self._client.embeddings.with_raw_response.create(**kwargs)
        data = sorted(json.loads(raw.text)["data"], key=lambda d: d["index"])
        return np.stack([np.frombuffer(base64.b64decode(d["embedding"]), dtype=np.float32) for d in data])

    def embed_documents(self, texts: List[str]) -> np.ndarray:
        texts = [t.replace("\n", " ") or " " for t in texts]
        batches = [texts[i:i + self.batch_size] for i in range(0, len(texts), self.batch_size)]
        if not batches:
            return np.zeros((0, self.dimensions or 1536), dtype=np.float32)

        results: List[Optional[np.ndarray]] = [None] * len(batches)
        done = 0
        with ThreadPoolExecutor(max_workers=min(self.max_workers, len(batches))) as pool:
            futures = {pool.submit(self._embed_batch, b): i for i, b in enumerate(batches)}
            for future in futures:  # in submission order; all run concurrently
                i = futures[future]
                results[i] = future.result()
                done += len(batches[i])
                if self.progress_callback:
                    self.progress_callback(done, len(texts))
        # A float32 matrix (not lists of Python floats): FAISS ingests it directly
        return np.vstack(results)

    def embed_query(self, text: str) -> List[float]:
        return self._embed_batch([text.replace("\n", " ") or " "])[0].tolist()
