"""
Training script for the Text-to-SQL Gen AI model using T5.
Fine-tunes t5-small on natural language to SQL pairs.
"""

import os
import sys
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


class NL2SQLDataset(Dataset):
    def __init__(self, data, tokenizer, max_input_len=128, max_target_len=128):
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


def train_model(epochs: int = 14, batch_size: int = 8, lr: float = 1e-3):
    print("=" * 60)
    print("🚀 Initializing NL2SQL Gen AI Model Training")
    print("=" * 60)

    # 1. Device selection
    if torch.cuda.is_available():
        device = torch.device("cuda")
        print(f"✅ Using GPU: {torch.cuda.get_device_name(0)}")
    else:
        device = torch.device("cpu")
        print("ℹ️ Using CPU")

    # 2. Tokenizer & Base Model
    print(f"📦 Loading base model '{MODEL_NAME}'...")
    tokenizer = AutoTokenizer.from_pretrained(MODEL_NAME)
    model = AutoModelForSeq2SeqLM.from_pretrained(MODEL_NAME)
    model.to(device)

    # 3. Data preparation
    raw_data = get_dataset()
    print(f"📊 Training dataset size: {len(raw_data)} query pairs")

    dataset = NL2SQLDataset(raw_data, tokenizer)
    dataloader = DataLoader(dataset, batch_size=batch_size, shuffle=True)

    # 4. Optimizer & LR Scheduler
    optimizer = AdamW(model.parameters(), lr=lr, weight_decay=0.01)
    total_steps = len(dataloader) * epochs
    warmup_steps = int(0.1 * total_steps)
    scheduler = get_linear_schedule_with_warmup(
        optimizer,
        num_warmup_steps=warmup_steps,
        num_training_steps=total_steps
    )

    # 5. Training loop
    model.train()
    start_time = time.time()
    print("\n🏃 Starting training loop...")

    for epoch in range(1, epochs + 1):
        epoch_loss = 0.0
        for step, batch in enumerate(dataloader, 1):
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
        print(f"Epoch [{epoch:02d}/{epochs:02d}] - Loss: {avg_loss:.4f}")

    elapsed = time.time() - start_time
    print(f"\n🎉 Training complete in {elapsed:.1f}s!")

    # 6. Save checkpoint
    MODEL_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    print(f"💾 Saving model weights to: {MODEL_OUTPUT_DIR}")
    model.save_pretrained(MODEL_OUTPUT_DIR)
    tokenizer.save_pretrained(MODEL_OUTPUT_DIR)
    print("✅ Model and tokenizer saved successfully!")

    # 7. Quick sample evaluation
    print("\n" + "=" * 60)
    print("🧪 Testing Sample Inferences")
    print("=" * 60)
    model.eval()

    test_queries = [
        "Show all customers from Mumbai",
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
                max_length=128,
                num_beams=4,
                early_stopping=True
            )
        pred_sql = tokenizer.decode(outputs[0], skip_special_tokens=True)
        print(f"\nInput: {q}")
        print(f"Predicted SQL: {pred_sql}")

    print("\n✅ Verification complete!")


if __name__ == "__main__":
    epochs = 20
    if len(sys.argv) > 1:
        try:
            epochs = int(sys.argv[1])
        except ValueError:
            pass
    train_model(epochs=epochs)
