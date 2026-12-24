"""PDF editor that changes only what you edit."""
import os

__version__ = "1.1.0"

# numpy sets memory aside for a thread on every processor core, some 400 MB, for a kind of
# arithmetic that is not used here.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
