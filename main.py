import os
import sys
import shutil
from pathlib import Path


def _resolve_source() -> Path | None:
    """Locate PREDICTED.json beside this file, or under /bot/ as a fallback."""
    here = Path(__file__).resolve().parent
    candidate = here / "PREDICTED.json"
    if candidate.is_file():
        return candidate

    fallback = Path("/bot/PREDICTED.json")
    if fallback.is_file():
        return fallback

    return None


def main() -> None:
    src = _resolve_source()
    if src is None:
        print("ERROR: PREDICTED.json not found beside script or at /bot/PREDICTED.json")
        sys.exit(1)

    out_dir_raw = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    out_dir = Path(out_dir_raw)
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        print(f"ERROR: cannot create output dir {out_dir}: {e}")
        sys.exit(1)

    dst = out_dir / "PREDICTED.json"
    try:
        with src.open("rb") as fsrc, dst.open("wb") as fdst:
            shutil.copyfileobj(fsrc, fdst)
    except OSError as e:
        print(f"ERROR: failed to copy {src} to {dst}: {e}")
        sys.exit(1)

    # Verify byte-identical
    src_bytes = src.read_bytes()
    dst_bytes = dst.read_bytes()
    if src_bytes != dst_bytes:
        print("ERROR: output file is not byte-identical to source")
        sys.exit(1)

    size = len(src_bytes)
    print(f"OK: copied PREDICTED.json ({size} bytes) to {dst}")


if __name__ == "__main__":
    main()
