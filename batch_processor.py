import os
import sys
import logging
import requests
from datetime import datetime
# ─────────────────────────────────────────
# Configuration — edit these as needed
# ─────────────────────────────────────────
SUBMIT_ENDPOINT      = "http://127.0.0.1:8000/submit"
AUDIO_FOLDER         = "../audio_files"
LOGS_FOLDER          = "../logs"
SUPPORTED_EXTENSIONS = (".wav", ".mp3", ".m4a")

# /submit parameters — adjust as needed
SKIP_QAC          = False
SKIP_PP           = False
SKIP_SPEAKER_ID   = False
REQUESTED_PAYLOAD = 0
REMOTE_CHANNELS   = ""
SPK_PER_CHANNEL   = ""

# ─────────────────────────────────────────
# Logging setup — one log file per run
# ─────────────────────────────────────────

os.makedirs(LOGS_FOLDER, exist_ok=True)
os.makedirs(AUDIO_FOLDER, exist_ok=True)

run_timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
log_file_path = os.path.join(LOGS_FOLDER, f"batch_{run_timestamp}.log")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    handlers=[
        logging.FileHandler(log_file_path),
        logging.StreamHandler(sys.stdout)
    ]
)
log = logging.getLogger(__name__)


# ─────────────────────────────────────────
# Submit a single audio file to /submit
# ─────────────────────────────────────────

def submit_file(file_path: str) -> dict:
    filename = os.path.basename(file_path)
    log.info(f"[{filename}] Starting submission...")

    try:
        with open(file_path, "rb") as f:
            files = {"upload_file": (filename, f, "audio/wav")}
            data  = {
                "skip_qac":          str(SKIP_QAC).lower(),
                "skip_pp":           str(SKIP_PP).lower(),
                "skip_speaker_id":   str(SKIP_SPEAKER_ID).lower(),
                "requested_payload": REQUESTED_PAYLOAD,
                "remote_channels":   REMOTE_CHANNELS,
                "spk_per_channel":   SPK_PER_CHANNEL,
            }
            response = requests.post(SUBMIT_ENDPOINT, files=files, data=data, timeout=60)

        # ── Parse response safely ────────────────────────────────────
        try:
            resp_json = response.json() or {}
        except Exception:
            resp_json = {}

        if response.status_code == 200:
            data_field = resp_json.get("data") or {}

            # Handle case where data is a dict (normal success)
            if isinstance(data_field, dict):
                task_id = data_field.get("task_id")
            else:
                task_id = None

            # Fallback — task_id at root level
            if not task_id:
                task_id = resp_json.get("task_id")

            # Server returned HTTP 200 but rejected the file internally
            if resp_json.get("error_codes") or not task_id:
                error_msg = (
                    resp_json.get("response_error_message")
                    or resp_json.get("message")
                    or "Server rejected the file"
                )
                log.error(f"[{filename}] REJECTED BY SERVER | {error_msg}")
                return {"file": filename, "status": "failed", "error": error_msg}

            log.info(f"[{filename}] SUCCESS | task_id={task_id}")
            return {"file": filename, "status": "success", "task_id": task_id}

        else:
            error_msg = (
                resp_json.get("response_error_message")
                or resp_json.get("detail")
                or response.text
            )
            log.error(f"[{filename}] FAILED | HTTP {response.status_code} | {error_msg}")
            return {"file": filename, "status": "failed", "error": f"HTTP {response.status_code} | {error_msg}"}

    except requests.exceptions.ConnectionError:
        log.error(f"[{filename}] FAILED | Cannot connect to {SUBMIT_ENDPOINT}")
        return {"file": filename, "status": "failed", "error": "Connection refused"}

    except requests.exceptions.Timeout:
        log.error(f"[{filename}] FAILED | Request timed out")
        return {"file": filename, "status": "failed", "error": "Timeout"}

    except Exception as e:
        log.error(f"[{filename}] FAILED | Unexpected error: {e}")
        return {"file": filename, "status": "failed", "error": str(e)}


# ─────────────────────────────────────────
# Main
# ─────────────────────────────────────────

def main():
    # Read batch size from command line argument
    batch_size = int(sys.argv[1]) if len(sys.argv) > 1 else None

    log.info("=" * 60)
    log.info(f"Batch processor started")
    log.info(f"Audio folder   : {AUDIO_FOLDER}")
    log.info(f"Submit endpoint: {SUBMIT_ENDPOINT}")
    log.info(f"Batch size     : {batch_size or 'ALL'}")
    log.info(f"Log file       : {log_file_path}")
    log.info("=" * 60)

    # Collect audio files
    all_files = [
        f for f in os.listdir(AUDIO_FOLDER)
        if f.lower().endswith(SUPPORTED_EXTENSIONS)
    ]

    if not all_files:
        log.warning(f"No audio files found in '{AUDIO_FOLDER}'. Exiting.")
        return

    # Apply batch size limit
    files_to_process = all_files[:batch_size] if batch_size else all_files
    log.info(f"Found {len(all_files)} audio file(s). Processing {len(files_to_process)}.")

    # Process each file one by one
    results = []
    success = 0
    failed  = 0
    rejected = 0

    for i, filename in enumerate(files_to_process, start=1):
        file_path = os.path.join(AUDIO_FOLDER, filename)
        log.info(f"--- File {i}/{len(files_to_process)} ---")
        result = submit_file(file_path)
        results.append(result)

        if result["status"] == "success":
            success += 1
        else:
            failed += 1
            # Distinguish server-rejected vs connection/timeout failures
            if "REJECTED BY SERVER" in result.get("error", "") or "Server rejected" in result.get("error", ""):
                rejected += 1

    # ── Summary ──────────────────────────────────────────────────────
    log.info("=" * 60)
    log.info(f"Batch complete  | Total={len(results)} | Success={success} | Failed={failed}")
    if rejected:
        log.info(f"Server rejected : {rejected} file(s) — check audio file integrity")
    log.info(f"Full log saved  : {log_file_path}")
    log.info("=" * 60)

    # Print failed file names for easy reference
    failed_files = [r["file"] for r in results if r["status"] == "failed"]
    if failed_files:
        log.info("Failed files:")
        for f in failed_files:
            log.info(f"{f}")


if __name__ == "__main__":
    main()