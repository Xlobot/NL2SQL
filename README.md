# NL2SQL Engine

Natural Language to PostgreSQL query engine combining a fine-tuned **T5-Small** Gen AI model, a deterministic rule-based SQL planner/validator fallback, and a standalone web dashboard.

## Project Structure

```text
NL2SQL/
└── nl2sql-engine/
    ├── app/
    │   ├── api/            # FastAPI backend & dashboard server
    │   ├── database/       # PostgreSQL connection & schema inspector
    │   ├── generation/     # SQLAlchemy query builder
    │   ├── matching/       # Fuzzy & rule-based schema matcher
    │   ├── ml/             # T5-Small training dataset, trainer & predictor
    │   ├── nlp/            # spaCy tokenizer, POS tagger & NER
    │   ├── planning/       # Query intermediate representation planner
    │   └── validation/     # sqlglot SQL syntax & schema validator
    ├── dashboard.html      # Single-file web UI
    ├── schema.json         # Cached schema fallback
    ├── requirements.txt    # Python dependencies
    └── .env.example        # Environment variable template
```

## Setup

1. **Create and activate virtual environment**
   ```powershell
   cd nl2sql-engine
   python -m venv venv
   venv\Scripts\Activate.ps1
   ```

2. **Install dependencies**
   ```powershell
   pip install -r requirements.txt
   ```

3. **Configure environment**
   Copy `.env.example` to `.env` and update your PostgreSQL credentials:
   ```powershell
   copy .env.example .env
   ```

4. **Train the local Gen AI model** *(generates `models/t5_nl2sql/`)*
   ```powershell
   python -m app.ml.trainer
   ```

5. **Run the FastAPI server & Web Dashboard**
   ```powershell
   uvicorn app.api.main:app --reload --host 0.0.0.0 --port 8000
   ```
   Open [http://localhost:8000](http://localhost:8000) in your browser.
