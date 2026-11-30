from clean_tb_data import run_pipeline as run_cleaning
from download_data import download_snapshot


def main() -> None:
    """Download a fresh dated WHO snapshot and run the cleaning pipeline."""
    snapshot_date = download_snapshot()
    run_cleaning(snapshot_date=snapshot_date)


if __name__ == "__main__":
    main()
