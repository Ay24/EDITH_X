from __future__ import annotations

import os
import sys
from pathlib import Path

# Opt into demo key and explicit test master secret only inside automated pytest suite
os.environ.setdefault("ALLOW_DEMO_KEY", "true")
os.environ.setdefault("NVIDIA_MODEL", "")
os.environ.setdefault("EDITH_SECRET_KEY", "test-only-aes256-master-secret-key-32bytes!")

# Add project root to sys.path
root_dir = Path(__file__).resolve().parent.parent
if str(root_dir) not in sys.path:
    sys.path.insert(0, str(root_dir))
