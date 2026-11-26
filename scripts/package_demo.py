"""Package the already-built workbench and its film credits for offline use."""

import argparse
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New .zip file")
    args = parser.parse_args()
    docs = ROOT / "docs"
    assets = [docs / "index.html", *sorted((docs / "demo").glob("*"))]
    with zipfile.ZipFile(args.output, "x") as archive:
        for source in assets:
            if source.is_file():
                entry = zipfile.ZipInfo(source.relative_to(docs).as_posix())
                entry.compress_type = (
                    zipfile.ZIP_STORED
                    if source.suffix == ".mp4"
                    else zipfile.ZIP_DEFLATED
                )
                archive.writestr(entry, source.read_bytes())


if __name__ == "__main__":
    main()
