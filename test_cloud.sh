#!/bin/bash
# ==============================================================================
# Pipeline Verification Script - Uploads test files and queries BigQuery
# ==============================================================================

# Exit immediately if a command exits with a non-zero status
set -e

PROJECT_ID="project-e56bb67c-6f1c-4a60-95a"
BUCKET_NAME="${PROJECT_ID}-document-ingest"
TABLE_ID="${PROJECT_ID}.document_pipeline.processed_metadata"

echo "========================================================"
echo "Starting Pipeline Cloud Verification Test"
echo "Project: ${PROJECT_ID}"
echo "========================================================"

# 1. Generate local test files
echo "Creating local test files..."
cat <<EOF > test_invoice.txt
INVOICE #99821
Date: 2026-06-16
Amount Due: $450.00
Payment due immediately.
EOF

cat <<EOF > test_report.txt
PROJECT STATUS REPORT
This quarterly project summary outlines the achievements of the serverless engineering team.
Overall progress is positive and on schedule.
EOF

# 2. Upload files to Cloud Storage
echo "Uploading test files to GCS bucket gs://${BUCKET_NAME}..."
gcloud storage cp test_invoice.txt "gs://${BUCKET_NAME}/test_invoice.txt"
gcloud storage cp test_report.txt "gs://${BUCKET_NAME}/test_report.txt"

# 3. Wait for processing pipeline
echo "Sleeping for 8 seconds to allow GCS notifications -> Pub/Sub -> Cloud Run -> BigQuery to propagate..."
sleep 8

# 4. Query BigQuery table to see metadata
echo "Querying BigQuery table..."
bq query --use_legacy_sql=false \
  "SELECT filename, word_count, tags, processed_at, gcs_uri FROM \`${TABLE_ID}\` WHERE filename IN ('test_invoice.txt', 'test_report.txt') ORDER BY processed_at DESC"

# 5. Clean up local test files
echo "Cleaning up local temporary test files..."
rm test_invoice.txt test_report.txt

echo "========================================================"
echo "Verification test completed successfully!"
echo "========================================================"
