"""
Training script for the Text-to-SQL Gen AI model using T5.
Fine-tunes t5-small on natural language to SQL pairs while adding missing
comparison operator tokens (<, <=, <>) to the SentencePiece vocabulary.
"""

import argparse
import time
from pathlib import Path
import torch
from torch.utils.data import Dataset, DataLoader
from transformers import (
    AutoTokenizer,
    AutoModelForSeq2SeqLM,
    get_linear_schedule_with_warmup
)
from torch.optim import AdamW

from app.ml.dataset import get_dataset, format_model_input

BASE_DIR = Path(__file__).resolve().parents[2]
MODEL_OUTPUT_DIR = BASE_DIR / "models" / "t5_nl2sql"
MODEL_NAME = "t5-small"
EXTRA_SQL_TOKENS = ["<", "<=", "<>"]


class NL2SQLDataset(Dataset):
    def __init__(self, data, tokenizer, max_input_len=160, max_target_len=160):
        self.data = data
        self.tokenizer = tokenizer
        self.max_input_len = max_input_len
        self.max_target_len = max_target_len

    def __len__(self):
        return len(self.data)

    def __getitem__(self, idx):
        item = self.data[idx]
        input_enc = self.tokenizer(
            item["input_text"],
            max_length=self.max_input_len,
            padding="max_length",
            truncation=True,
            return_tensors="pt"
        )
        target_enc = self.tokenizer(
            item["target_text"],
            max_length=self.max_target_len,
            padding="max_length",
            truncation=True,
            return_tensors="pt"
        )

        labels = target_enc.input_ids.squeeze(0)
        # Replace padding token id with -100 so it is ignored by CrossEntropyLoss
        labels[labels == self.tokenizer.pad_token_id] = -100

        return {
            "input_ids": input_enc.input_ids.squeeze(0),
            "attention_mask": input_enc.attention_mask.squeeze(0),
            "labels": labels
        }


def _ensure_sql_operator_tokens(tokenizer, model) -> int:
    """
    t5-small's SentencePiece vocabulary maps '<' to <unk>, which silently deletes '<'
    and breaks '<=' / '<>' on decode. Add them as explicit tokens and initialize
    new embeddings from semantically aligned existing tokens ('less', '=').
    """
    missing = [tok for tok in EXTRA_SQL_TOKENS if tok not in tokenizer.get_vocab()]
    if not missing:
        return 0

    added = tokenizer.add_tokens(missing)
    if added > 0:
        old_size = model.get_input_embeddings().weight.shape[0]
        model.resize_token_embeddings(len(tokenizer))
        _reinit_operator_embeddings(tokenizer, model, old_size=old_size)
    return added


def _reinit_operator_embeddings(tokenizer, model, old_size: int | None = None) -> None:
    """Initialize/align added operator tokens with semantically opposite/distinct anchors."""
    less_ids = tokenizer.encode("less", add_special_tokens=False)
    eq_ids = tokenizer.encode("=", add_special_tokens=False)
    ne_ids = tokenizer.encode("!=", add_special_tokens=False)
    less_id = less_ids[0] if less_ids else None
    eq_id = eq_ids[0] if eq_ids else None
    ne_id = ne_ids[0] if ne_ids else None

    with torch.no_grad():
        in_emb = model.get_input_embeddings().weight
        out_emb = model.get_output_embeddings().weight if model.get_output_embeddings() is not None else None
        for tok in EXTRA_SQL_TOKENS:
            tok_id = tokenizer.convert_tokens_to_ids(tok)
            if old_size is not None and tok_id < old_size:
                continue
            anchor = less_id
            if tok == "<=" and less_id is not None and eq_id is not None:
                vec = 0.5 * (in_emb[less_id] + in_emb[eq_id])
            elif tok == "<>" and ne_id is not None:
                vec = in_emb[ne_id].clone()
            elif anchor is not None:
                vec = in_emb[anchor].clone()
            else:
                continue
            in_emb[tok_id] = vec
            if out_emb is not None and out_emb.data_ptr() != in_emb.data_ptr():
                out_emb[tok_id] = vec.clone()


def train_model(epochs: int = 16, batch_size: int = 8, lr: float = 1e-3, resume: bool = False):
    print("=" * 60)
    print("Initializing NL2SQL Gen AI Model Training")
    print("=" * 60)

    if torch.cuda.is_available():
        device = torch.device("cuda")
        print(f"Using GPU: {torch.cuda.get_device_name(0)}")
    else:
        device = torch.device("cpu")
        print("Using CPU")

    source_model = str(MODEL_OUTPUT_DIR) if (resume and (MODEL_OUTPUT_DIR / "config.json").exists()) else MODEL_NAME
    print(f"Loading model from '{source_model}'...")
    tokenizer = AutoTokenizer.from_pretrained(source_model)
    model = AutoModelForSeq2SeqLM.from_pretrained(source_model)

    added_tokens = _ensure_sql_operator_tokens(tokenizer, model)
    if added_tokens:
        print(f"Added {added_tokens} missing SQL operator token(s): {EXTRA_SQL_TOKENS}")
    elif resume:
        # Ensure operator embeddings are cleanly seeded away from '>' if resuming
        _reinit_operator_embeddings(tokenizer, model)

    model.to(device)

    raw_data = get_dataset()
    print(f"Training dataset size: {len(raw_data)} query pairs")

    dataset = NL2SQLDataset(raw_data, tokenizer)
    dataloader = DataLoader(dataset, batch_size=batch_size, shuffle=True)

    optimizer = AdamW(model.parameters(), lr=lr, weight_decay=0.01)
    total_steps = len(dataloader) * epochs
    warmup_steps = int(0.1 * total_steps)
    scheduler = get_linear_schedule_with_warmup(
        optimizer,
        num_warmup_steps=warmup_steps,
        num_training_steps=total_steps
    )

    model.train()
    start_time = time.time()
    print("\nStarting training loop...")

    for epoch in range(1, epochs + 1):
        epoch_loss = 0.0
        for batch in dataloader:
            input_ids = batch["input_ids"].to(device)
            attention_mask = batch["attention_mask"].to(device)
            labels = batch["labels"].to(device)

            optimizer.zero_grad()
            outputs = model(
                input_ids=input_ids,
                attention_mask=attention_mask,
                labels=labels
            )
            loss = outputs.loss
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), max_norm=1.0)

            optimizer.step()
            scheduler.step()

            epoch_loss += loss.item()

        avg_loss = epoch_loss / len(dataloader)
        print(f"Epoch [{epoch:02d}/{epochs:02d}] - Loss: {avg_loss:.4f}", flush=True)

    elapsed = time.time() - start_time
    print(f"\nTraining complete in {elapsed:.1f}s!")

    MODEL_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    print(f"Saving model weights to: {MODEL_OUTPUT_DIR}")
    model.save_pretrained(MODEL_OUTPUT_DIR)
    tokenizer.save_pretrained(MODEL_OUTPUT_DIR)
    print("Model and tokenizer saved successfully!")

    print("\n" + "=" * 60)
    print("Testing Sample Inferences")
    print("=" * 60)
    model.eval()

    test_queries = [
        "Show all customers from Mumbai",
        "Orders above 4000",
        "Find products costing less than 2000",
        "Customers from Delhi with orders under 7500",
        "How many customers are there?"
    ]

    for q in test_queries:
        prompt = format_model_input(q)
        inputs = tokenizer(prompt, return_tensors="pt").to(device)
        with torch.no_grad():
            outputs = model.generate(
                **inputs,
                max_length=160,
                num_beams=4,
                repetition_penalty=1.2,
                early_stopping=True
            )
        pred_sql = tokenizer.decode(outputs[0], skip_special_tokens=True)
        print(f"\nInput: {q}")
        print(f"Predicted SQL: {pred_sql}")

    print("\nVerification complete!")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Train NL2SQL T5-Small model")
    parser.add_argument("epochs", nargs="?", type=int, default=16, help="Number of training epochs")
    parser.add_argument("--batch-size", type=int, default=8)
    parser.add_argument("--lr", type=float, default=1e-3)
    parser.add_argument("--resume", action="store_true", help="Resume fine-tuning from saved weights")
    args = parser.parse_args()
    train_model(epochs=args.epochs, batch_size=args.batch_size, lr=args.lr, resume=args.resume)
