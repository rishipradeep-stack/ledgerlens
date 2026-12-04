import os
import tempfile
from pathlib import Path

# Tests train into a throwaway folder, so they never overwrite your real app/ml/models/categorizer.joblib.
os.environ["MODEL_PATH"] = str(Path(tempfile.mkdtemp()) / "categorizer.joblib")
# Empty (not unset) so load_dotenv can't switch model persistence on from your api/.env: tests never touch Storage.
os.environ["MODEL_SYNC_EMAIL"] = ""
os.environ["OLLAMA_MODEL"] = ""  # tests never call a real local LLM; test_cascade mocks it
