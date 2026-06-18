import base64
import json
import os
import logging
from datetime import datetime, timezone
from flask import Flask, request, jsonify
from google.cloud import storage
from google.cloud import bigquery

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = Flask(__name__)

# Read configuration from environment variables
DATASET_ID = os.getenv("BIGQUERY_DATASET", "document_pipeline")
TABLE_ID = os.getenv("BIGQUERY_TABLE", "processed_metadata")

# Initialize GCP clients
# Note: Google Cloud clients automatically pick up credentials from the environment
# when running on Cloud Run (via the default compute service account).
storage_client = storage.Client()
bq_client = bigquery.Client()

def simulate_ocr(text_content, filename):
    """
    Simulates OCR processing by parsing the text content to count words 
    and match keywords to generate relevant tags.
    """
    if not text_content:
        return 0, "empty"

    # Clean and split the text into words to compute count
    words = text_content.split()
    word_count = len(words)
    
    # Tag extraction based on simple keyword search (case-insensitive)
    content_lower = text_content.lower()
    tags = []
    
    keywords = {
        "invoice": ["invoice", "bill", "receipt", "payment", "due date", "amount"],
        "report": ["report", "annual", "quarterly", "summary", "analysis", "project"],
        "resume": ["resume", "cv", "experience", "education", "skills", "employment"],
        "correspondence": ["letter", "dear", "sincerely", "regards", "email", "memo"],
    }
    
    for tag, keys in keywords.items():
        if any(key in content_lower for key in keys):
            tags.append(tag)
            
    # Also tag by file extension as a fallback
    _, ext = os.path.splitext(filename.lower())
    if ext:
        tags.append(ext.lstrip('.'))
        
    if not tags:
        tags.append("document")
        
    # Remove duplicates and join with commas
    unique_tags = list(set(tags))
    tags_str = ", ".join(unique_tags)
    
    return word_count, tags_str

@app.route("/", methods=["POST"])
def handle_pubsub_message():
    """
    HTTP POST endpoint to receive Pub/Sub messages pushed by the subscription.
    """
    envelope = request.get_json()
    if not envelope:
        msg = "No Pub/Sub message received"
        logger.error(msg)
        return jsonify({"error": msg}), 400

    if not isinstance(envelope, dict) or "message" not in envelope:
        msg = "Invalid Pub/Sub message format"
        logger.error(msg)
        return jsonify({"error": msg}), 400

    pubsub_message = envelope["message"]
    
    if "data" not in pubsub_message:
        msg = "Pub/Sub message contains no data payload"
        logger.error(msg)
        return jsonify({"error": msg}), 400

    try:
        # Pub/Sub data is base64 encoded
        data_str = base64.b64decode(pubsub_message["data"]).decode("utf-8")
        gcs_event = json.loads(data_str)
    except Exception as e:
        msg = f"Failed to parse Pub/Sub message payload: {e}"
        logger.error(msg)
        return jsonify({"error": msg}), 400

    # Extract bucket and object name from the GCS notification payload
    bucket_name = gcs_event.get("bucket")
    blob_name = gcs_event.get("name")
    
    if not bucket_name or not blob_name:
        # Some GCS events might not be object creation (e.g. deletions or metadata changes)
        # We acknowledge the message and skip to avoid infinite Pub/Sub retries.
        logger.info("Skipping event: missing bucket or object name (might not be an upload event).")
        return jsonify({"status": "ignored"}), 200

    logger.info(f"Processing file: gs://{bucket_name}/{blob_name}")

    try:
        # Download file content from GCS
        bucket = storage_client.bucket(bucket_name)
        blob = bucket.blob(blob_name)
        
        # Read the file as text for simulated OCR
        try:
            # Check if it's text-like content.
            # If download fails because of decoding, we fall back to generic binary file logic.
            content = blob.download_as_text(encoding="utf-8")
            word_count, tags = simulate_ocr(content, blob_name)
        except Exception as ocr_err:
            logger.warning(f"Could not read blob as UTF-8 text ({ocr_err}). Treating as binary.")
            # Binary fallback
            word_count = 0
            _, ext = os.path.splitext(blob_name.lower())
            tags = f"binary, {ext.lstrip('.')}" if ext else "binary"

        # Stream metadata to BigQuery
        project_id = bq_client.project
        table_full_id = f"{project_id}.{DATASET_ID}.{TABLE_ID}"
        
        row_to_insert = {
            "filename": blob_name,
            "processed_at": datetime.now(timezone.utc).isoformat(),
            "word_count": word_count,
            "tags": tags,
            "gcs_uri": f"gs://{bucket_name}/{blob_name}"
        }
        
        logger.info(f"Streaming row to BigQuery {table_full_id}: {row_to_insert}")
        
        errors = bq_client.insert_rows_json(table_full_id, [row_to_insert])
        if errors:
            logger.error(f"Errors occurred while inserting rows to BigQuery: {errors}")
            return jsonify({"error": f"BigQuery write errors: {errors}"}), 500
            
        logger.info("Successfully processed document and saved metadata to BigQuery.")
        return jsonify({"status": "success", "file": blob_name}), 200

    except Exception as e:
        logger.error(f"Error during document processing pipeline: {e}", exc_info=True)
        # We return a 500 error which will tell Pub/Sub to retry this message.
        return jsonify({"error": str(e)}), 500

if __name__ == "__main__":
    port = int(os.getenv("PORT", 8080))
    app.run(host="0.0.0.0", port=port)
