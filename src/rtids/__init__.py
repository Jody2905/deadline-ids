"""deadline-ids: real-time, deadline-aware scheduling for flow-based intrusion detection."""

# Where the sibling ae-ids-cicids2017 repo keeps its outputs, relative to its root.
AEIDS_LAYOUT = {
    "data": "data/processed/flows.parquet",
    "models": "models",
    "results": "results",
}

# The detectors this project can run. "tree" and "zmax" are the cheap fallbacks defined in models.py.
MODELS = ("ae", "if", "rf", "zmax", "tree")
