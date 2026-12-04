import os
import tempfile
from pathlib import Path

# Tests train into a throwaway folder, so they never overwrite your real app/ml/models/categorizer.joblib.
os.environ["MODEL_PATH"] = str(Path(tempfile.mkdtemp()) / "categorizer.joblib")
