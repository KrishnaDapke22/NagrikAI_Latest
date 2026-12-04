import numpy as np
from sklearn.metrics.pairwise import cosine_similarity
from typing import List, Dict, Any, Tuple
import joblib
import os

class SemanticDuplicateDetector:
    def __init__(self):
        models_dir = os.path.join(os.path.dirname(__file__), "..", "..", "models")
        tfidf_path = os.path.join(models_dir, "category_tfidf.joblib")
        if os.path.exists(tfidf_path):
            self.vectorizer = joblib.load(tfidf_path)
        else:
            self.vectorizer = None

    def _load_vectorizer(self):
        if self.vectorizer is None:
            models_dir = os.path.join(os.path.dirname(__file__), "..", "..", "models")
            tfidf_path = os.path.join(models_dir, "category_tfidf.joblib")
            if os.path.exists(tfidf_path):
                self.vectorizer = joblib.load(tfidf_path)

    def get_embedding(self, text: str) -> np.ndarray:
        self._load_vectorizer()
        if self.vectorizer is None:
            return np.zeros(1, dtype=float)
        vec = self.vectorizer.transform([text]).toarray()[0]
        norm = np.linalg.norm(vec)
        if norm > 0:
            vec = vec / norm
        return vec

    def get_embeddings_batch(self, texts: List[str]) -> np.ndarray:
        self._load_vectorizer()
        if self.vectorizer is None or not texts:
            return np.zeros((len(texts), 1), dtype=float)
        mat = self.vectorizer.transform(texts).toarray()
        norms = np.linalg.norm(mat, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return mat / norms

    def find_duplicates(
        self,
        query_text: str,
        existing_complaints: List[Dict[str, Any]],
        threshold: float = 0.55
    ) -> Tuple[List[Dict[str, Any]], float, int]:
        """
        Calculates cosine similarity of query against existing complaints in batch.
        Returns:
            similar_list: sorted list of {id, title, similarity_score, category, status}
            duplicate_probability: float between 0.0 and 1.0
            similar_count: integer count of similar complaints >= threshold
        """
        if not existing_complaints or not query_text.strip():
            return [], 0.0, 0

        self._load_vectorizer()
        if self.vectorizer is None:
            return [], 0.0, 0

        query_vec = self.get_embedding(query_text).reshape(1, -1)
        comp_texts = [f"{c.get('title', '')} {c.get('description', '')}".strip() for c in existing_complaints]
        comp_matrix = self.get_embeddings_batch(comp_texts)
        sims = cosine_similarity(query_vec, comp_matrix)[0]

        similar_items = []
        max_score = float(np.max(sims)) if len(sims) > 0 else 0.0

        for idx, sim in enumerate(sims):
            sim_val = float(sim)
            if sim_val >= threshold:
                comp = existing_complaints[idx]
                similar_items.append({
                    "id": comp.get("id"),
                    "similar_complaint_id": comp.get("id"),
                    "title": comp.get("title"),
                    "similarity_score": round(sim_val, 3),
                    "category": comp.get("category"),
                    "status": comp.get("status"),
                    "created_at": comp.get("created_at")
                })

        similar_items.sort(key=lambda x: x["similarity_score"], reverse=True)
        similar_count = len(similar_items)

        dup_prob = round(max(0.0, min(1.0, (max_score - threshold) / (1.0 - threshold + 1e-5))), 2) if max_score >= threshold else 0.0

        return similar_items[:10], dup_prob, similar_count

duplicate_detector = SemanticDuplicateDetector()
