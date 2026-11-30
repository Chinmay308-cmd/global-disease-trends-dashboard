import datetime
import hashlib
import urllib.request
from pathlib import Path

DATASETS = {
    "TB_burden_countries": (
        "https://extranet.who.int/tme/generateCSV.asp?ds=estimates"
    ),
    "TB_burden_age_sex": (
        "https://extranet.who.int/tme/generateCSV.asp?ds=estimates_age_sex"
    ),
    "TB_data_dictionary": (
        "https://extranet.who.int/tme/generateCSV.asp?ds=dictionary"
    ),
}


def generate_sha256(filepath: Path) -> str:
    """Calculate the SHA-256 checksum of a file."""
    sha256_hash = hashlib.sha256()
    with open(filepath, "rb") as f:
        for byte_block in iter(lambda: f.read(4096), b""):
            sha256_hash.update(byte_block)
    return sha256_hash.hexdigest()


def download_snapshot(
    snapshot_date: str | None = None,
    project_root: Path = Path("."),
) -> str:
    """Download WHO TB CSVs into data/raw/<date>/ and write download_manifest.txt."""
    date_str = snapshot_date or datetime.date.today().strftime("%Y-%m-%d")
    output_dir = project_root / "data" / "raw" / date_str
    output_dir.mkdir(parents=True, exist_ok=True)

    manifest_file = output_dir / "download_manifest.txt"
    print(f"Creating data snapshot in: {output_dir}\n")

    with open(manifest_file, "w", encoding="utf-8") as manifest:
        manifest.write(f"Data Snapshot Date: {date_str}\n")
        manifest.write("=" * 60 + "\n\n")

        for base_name, url in DATASETS.items():
            filename = f"{base_name}_{date_str}.csv"
            filepath = output_dir / filename

            print(f"Downloading {filename}...")
            urllib.request.urlretrieve(url, filepath)
            file_hash = generate_sha256(filepath)

            manifest.write(f"File: {filename}\n")
            manifest.write(f"Source URL: {url}\n")
            manifest.write(f"Download Date: {date_str}\n")
            manifest.write(f"SHA-256: {file_hash}\n")
            manifest.write("-" * 60 + "\n")

    print("\nAll files saved successfully.")
    print(f"Manifest written to: {manifest_file}")
    return date_str


if __name__ == "__main__":
    download_snapshot()
