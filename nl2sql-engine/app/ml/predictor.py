"""
Inference module for the Text-to-SQL Gen AI model.
Thread-safe lazy loader and predictor using fine-tuned T5-Small.
"""

import logging
import threading
from pathlib import Path
from typing import Optional
import torch
from transformers import AutoTokenizer, AutoModelForSeq2SeqLM

from app.ml.dataset import format_model_input, SCHEMA_PROMPT

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parents[2]
MODEL_DIR = BASE_DIR / "models" / "t5_nl2sql"


class GenAISQLPredictor:
    def __init__(self, model_dir: Optional[Path] = None):
        self.model_dir = model_dir or MODEL_DIR
        self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        self.tokenizer = None
        self.model = None
        self._lock = threading.Lock()

    def is_trained(self) -> bool:
        """Check if fine-tuned weights exist on disk."""
        return (self.model_dir / "config.json").exists()

    def load(self):
        """Load tokenizer and model onto target device (thread-safe)."""
        if self.model is not None:
            return

        with self._lock:
            if self.model is not None:
                return

            if not self.is_trained():
                raise FileNotFoundError(
                    f"Trained model not found at '{self.model_dir}'. "
                    f"Please run 'python -m app.ml.trainer' first."
                )

            logger.info("Loading fine-tuned Gen AI SQL model from %s on %s", self.model_dir, self.device)
            self.tokenizer = AutoTokenizer.from_pretrained(str(self.model_dir))
            self.model = AutoModelForSeq2SeqLM.from_pretrained(str(self.model_dir))
            self.model.to(self.device)
            self.model.eval()

    def generate_sql(self, question: str, schema: Optional[str] = None) -> str:
        """
        Generate an SQL query from a natural language question using the trained model.
        """
        self.load()

        prompt = format_model_input(question, schema=schema or SCHEMA_PROMPT)
        inputs = self.tokenizer(
            prompt,
            return_tensors="pt",
            truncation=True,
            max_length=160,
        ).to(self.device)

        with self._lock:
            with torch.no_grad():
                outputs = self.model.generate(
                    **inputs,
                    max_length=160,
                    num_beams=4,
                    repetition_penalty=1.2,
                    early_stopping=True
                )

        sql = self.tokenizer.decode(outputs[0], skip_special_tokens=True).strip()
        if sql and not sql.endswith(";"):
            sql += ";"

        return sql


_predictor: Optional[GenAISQLPredictor] = None
_predictor_lock = threading.Lock()


def get_predictor() -> GenAISQLPredictor:
    global _predictor
    if _predictor is None:
        with _predictor_lock:
            if _predictor is None:
                _predictor = GenAISQLPredictor()
    return _predictor


if __name__ == "__main__":
    predictor = get_predictor()
    if not predictor.is_trained():
        print("Model has not been trained yet. Run 'python -m app.ml.trainer' to train.")
    else:
        test_questions = [
            "Show customers from Mumbai",
            "Orders above 4000",
            "Find products costing less than 2000",
            "Customers from Delhi with orders under 7500",
            "What is the average price of products in each category?",
            "What are the top 5 most expensive products?"
        ]
        for q in test_questions:
            sql = predictor.generate_sql(q)
            print(f"Q: {q}")
            print(f"SQL: {sql}\n")
