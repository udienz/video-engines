from __future__ import annotations

import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "services/api/src"))
sys.path.insert(0, str(ROOT / "services/orchestrator/src"))
sys.path.insert(0, str(ROOT / "packages/shared/src"))
sys.path.insert(0, str(ROOT / "packages/persistence/src"))
sys.path.insert(0, str(ROOT / "packages/artifact-storage/src"))

from ve_api.app import create_app  # noqa: E402
from ve_api.config import ApiSettings  # noqa: E402
from ve_orchestrator.artifacts import StorageSettings  # noqa: E402

app = create_app(
    ApiSettings(database_url="postgresql://openapi:openapi@127.0.0.1/openapi"),
    StorageSettings(dir=Path("/tmp/video-engines-openapi")),
)
print(json.dumps(app.openapi(), indent=2, sort_keys=True))
