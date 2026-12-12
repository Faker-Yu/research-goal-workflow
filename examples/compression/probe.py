"""Measure encoded size including the zlib envelope, then verify reconstruction."""

import json
import os
from pathlib import Path
import sys
import zlib


source = Path(sys.argv[1]).read_bytes()
encoded = zlib.compress(source)
output = Path(os.environ["RESEARCH_RUN_DIR"])
(output / "payload.zlib").write_bytes(encoded)
(output / "result.json").write_text(json.dumps({
    "original": len(source),
    "compressed": len(encoded),
    "lossless": zlib.decompress(encoded) == source,
}) + "\n", encoding="utf-8")
