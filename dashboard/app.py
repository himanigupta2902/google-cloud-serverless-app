import os
import logging
from flask import Flask, render_template, jsonify
from google.cloud import bigquery

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = Flask(__name__)

# BigQuery details
PROJECT_ID = "project-e56bb67c-6f1c-4a60-95a"
DATASET_ID = "document_pipeline"
TABLE_ID = "processed_metadata"
FULL_TABLE_PATH = f"{PROJECT_ID}.{DATASET_ID}.{TABLE_ID}"

# Initialize BigQuery Client
# On a local machine, it will use the user's gcloud authenticated credentials.
try:
    bq_client = bigquery.Client(project=PROJECT_ID)
except Exception as e:
    logger.error(f"Failed to initialize BigQuery client: {e}")
    bq_client = None

def get_processed_documents():
    """
    Queries BigQuery to fetch all records sorted by processed_at in descending order.
    """
    if not bq_client:
        raise Exception("BigQuery client is not initialized.")
        
    query = f"""
        SELECT 
            filename, 
            processed_at, 
            tags, 
            word_count, 
            gcs_uri 
        FROM `{FULL_TABLE_PATH}` 
        ORDER BY processed_at DESC
    """
    
    logger.info(f"Running BigQuery query: {query}")
    query_job = bq_client.query(query)
    results = query_job.result()
    
    documents = []
    all_tags = set()
    
    for row in results:
        # Parse tags
        tag_list = [t.strip() for t in row.tags.split(',') if t.strip()] if row.tags else []
        for tag in tag_list:
            all_tags.add(tag)
            
        # Format the timestamp for better readability
        # row.processed_at is a datetime object
        formatted_date = row.processed_at.strftime("%Y-%m-%d %H:%M:%S UTC") if row.processed_at else "N/A"
        
        documents.append({
            "filename": row.filename,
            "processed_at": formatted_date,
            "tags": tag_list,
            "tags_raw": row.tags or "",
            "word_count": row.word_count,
            "gcs_uri": row.gcs_uri
        })
        
    return documents, sorted(list(all_tags))

@app.route("/")
def index():
    """
    Dashboard home page. Fetches records from BigQuery and renders the HTML dashboard.
    """
    error_message = None
    documents = []
    unique_tags = []
    
    try:
        documents, unique_tags = get_processed_documents()
    except Exception as e:
        logger.error(f"Error fetching documents from BigQuery: {e}")
        error_message = str(e)
        
    # Calculate some helper stats
    total_files = len(documents)
    total_words = sum(doc["word_count"] for doc in documents) if documents else 0
    avg_words = int(total_words / total_files) if total_files > 0 else 0
    
    stats = {
        "total_files": total_files,
        "total_words": total_words,
        "avg_words": avg_words,
        "total_tags": len(unique_tags)
    }

    return render_template(
        "index.html", 
        documents=documents, 
        unique_tags=unique_tags, 
        stats=stats,
        error_message=error_message
    )

if __name__ == "__main__":
    # Host on 0.0.0.0 and port 8000 for local access
    port = int(os.getenv("PORT", 8000))
    logger.info(f"Starting dashboard web app on http://localhost:{port}")
    app.run(host="0.0.0.0", port=port, debug=True)
