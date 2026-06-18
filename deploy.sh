#!/bin/bash
# ==============================================================================
# Deployment script for Serverless Event-Driven Document Processing Pipeline
# ==============================================================================

# Exit immediately if a command exits with a non-zero status
set -e

# Configuration variables
PROJECT_ID="project-e56bb67c-6f1c-4a60-95a"
REGION="us-central1"
SERVICE_NAME="document-processor"
BUCKET_NAME="${PROJECT_ID}-document-ingest"
TOPIC_NAME="gcs-file-uploads"
SUBSCRIPTION_NAME="document-processor-sub"
BQ_DATASET="document_pipeline"
BQ_TABLE="processed_metadata"

# Service Account Names
RUN_SA_NAME="doc-processor-sa"
PUBSUB_SA_NAME="pubsub-invoker-sa"

echo "========================================================"
echo "Starting deployment for project: ${PROJECT_ID}"
echo "========================================================"

# 1. Set the gcloud project context
echo "Setting active GCP project..."
gcloud config set project "${PROJECT_ID}"

# 2. Enable Required APIs
echo "Enabling required Google Cloud APIs..."
gcloud services enable \
    run.googleapis.com \
    pubsub.googleapis.com \
    storage.googleapis.com \
    bigquery.googleapis.com \
    artifactregistry.googleapis.com \
    cloudbuild.googleapis.com

# 3. Create BigQuery Dataset and Table
echo "Creating BigQuery Dataset..."
if ! bq show --dataset "${PROJECT_ID}:${BQ_DATASET}" >/dev/null 2>&1; then
    bq mk --location="${REGION}" --dataset "${PROJECT_ID}:${BQ_DATASET}"
    echo "BigQuery Dataset '${BQ_DATASET}' created."
else
    echo "BigQuery Dataset '${BQ_DATASET}' already exists."
fi

echo "Creating BigQuery Table..."
if ! bq show "${PROJECT_ID}:${BQ_DATASET}.${BQ_TABLE}" >/dev/null 2>&1; then
    bq mk --table \
        --description "Metadata extracted from processed documents" \
        "${PROJECT_ID}:${BQ_DATASET}.${BQ_TABLE}" \
        filename:STRING,processed_at:TIMESTAMP,word_count:INTEGER,tags:STRING,gcs_uri:STRING
    echo "BigQuery Table '${BQ_TABLE}' created."
else
    echo "BigQuery Table '${BQ_TABLE}' already exists."
fi

# 4. Create Cloud Storage Bucket
echo "Creating Cloud Storage Bucket..."
if ! gcloud storage buckets describe "gs://${BUCKET_NAME}" >/dev/null 2>&1; then
    gcloud storage buckets create "gs://${BUCKET_NAME}" --location="${REGION}"
    echo "Cloud Storage Bucket 'gs://${BUCKET_NAME}' created."
else
    echo "Cloud Storage Bucket 'gs://${BUCKET_NAME}' already exists."
fi

# Get Project Number for IAM bindings
PROJECT_NUMBER=$(gcloud projects describe "${PROJECT_ID}" --format="value(projectNumber)")

# 5. Set up Service Accounts and IAM Roles
echo "Setting up Cloud Run Service Account..."
RUN_SA_EMAIL="${RUN_SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"
if ! gcloud iam service-accounts describe "${RUN_SA_EMAIL}" >/dev/null 2>&1; then
    gcloud iam service-accounts create "${RUN_SA_NAME}" \
        --description="Service Account for Cloud Run document processor" \
        --display-name="Document Processor SA"
    echo "Service Account ${RUN_SA_EMAIL} created."
else
    echo "Service Account ${RUN_SA_EMAIL} already exists."
fi

# Grant permissions to the Cloud Run Service Account
echo "Granting roles to Cloud Run Service Account..."
# GCS: Read files
gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
    --member="serviceAccount:${RUN_SA_EMAIL}" \
    --role="roles/storage.objectViewer" >/dev/null

# BigQuery: Write metadata (Data Editor)
gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
    --member="serviceAccount:${RUN_SA_EMAIL}" \
    --role="roles/bigquery.dataEditor" >/dev/null

# BigQuery: Query / Job creator (User)
gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
    --member="serviceAccount:${RUN_SA_EMAIL}" \
    --role="roles/bigquery.user" >/dev/null

# 6. Deploy Cloud Run Service
# We deploy from source directly. This builds the container with Cloud Build
# and pushes it to Artifact Registry, then deploys to Cloud Run.
echo "Deploying Cloud Run service '${SERVICE_NAME}' from source..."
gcloud run deploy "${SERVICE_NAME}" \
    --source ./processor \
    --region "${REGION}" \
    --service-account "${RUN_SA_EMAIL}" \
    --set-env-vars "BIGQUERY_DATASET=${BQ_DATASET},BIGQUERY_TABLE=${BQ_TABLE}" \
    --no-allow-unauthenticated \
    --quiet

# Retrieve the deployed service URL
SERVICE_URL=$(gcloud run services describe "${SERVICE_NAME}" --region="${REGION}" --format='value(status.url)')
echo "Cloud Run service deployed at: ${SERVICE_URL}"

# 7. Set up Pub/Sub Topic and GCS Permissions
echo "Creating Pub/Sub Topic..."
if ! gcloud pubsub topics describe "${TOPIC_NAME}" >/dev/null 2>&1; then
    gcloud pubsub topics create "${TOPIC_NAME}"
    echo "Pub/Sub Topic '${TOPIC_NAME}' created."
else
    echo "Pub/Sub Topic '${TOPIC_NAME}' already exists."
fi

# Allow GCS Service Account to publish to our Pub/Sub Topic
echo "Granting publish permissions to Cloud Storage Service Agent..."
GCS_SA_EMAIL="service-${PROJECT_NUMBER}@gs-project-accounts.iam.gserviceaccount.com"
gcloud pubsub topics add-iam-policy-binding "${TOPIC_NAME}" \
    --member="serviceAccount:${GCS_SA_EMAIL}" \
    --role="roles/pubsub.publisher" >/dev/null

# 8. Create Pub/Sub Push Subscription to Cloud Run
echo "Setting up Pub/Sub Invoker Service Account..."
PUBSUB_SA_EMAIL="${PUBSUB_SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"
if ! gcloud iam service-accounts describe "${PUBSUB_SA_EMAIL}" >/dev/null 2>&1; then
    gcloud iam service-accounts create "${PUBSUB_SA_NAME}" \
        --description="Service Account for Pub/Sub subscription to invoke Cloud Run" \
        --display-name="Pub/Sub Invoker SA"
    echo "Service Account ${PUBSUB_SA_EMAIL} created."
else
    echo "Service Account ${PUBSUB_SA_EMAIL} already exists."
fi

# Allow Pub/Sub SA to invoke our Cloud Run service
echo "Granting invoker permissions on Cloud Run to Pub/Sub Service Account..."
gcloud run services add-iam-policy-binding "${SERVICE_NAME}" \
    --region="${REGION}" \
    --member="serviceAccount:${PUBSUB_SA_EMAIL}" \
    --role="roles/run.invoker" >/dev/null

# Create Push Subscription
echo "Creating Pub/Sub Push Subscription..."
if ! gcloud pubsub subscriptions describe "${SUBSCRIPTION_NAME}" >/dev/null 2>&1; then
    gcloud pubsub subscriptions create "${SUBSCRIPTION_NAME}" \
        --topic="${TOPIC_NAME}" \
        --push-endpoint="${SERVICE_URL}" \
        --push-auth-service-account="${PUBSUB_SA_EMAIL}"
    echo "Pub/Sub Subscription '${SUBSCRIPTION_NAME}' created."
else
    # Update the push endpoint just in case it changed
    gcloud pubsub subscriptions update "${SUBSCRIPTION_NAME}" \
        --push-endpoint="${SERVICE_URL}" \
        --push-auth-service-account="${PUBSUB_SA_EMAIL}"
    echo "Pub/Sub Subscription '${SUBSCRIPTION_NAME}' updated."
fi

# 9. Create Cloud Storage Notification trigger
echo "Configuring Cloud Storage Notifications to Pub/Sub..."
# We check if a notification config already exists for the bucket and topic
NOTIFICATION_EXISTS=$(gcloud storage buckets notifications list "gs://${BUCKET_NAME}" --format="value(topic)" | grep -F "${TOPIC_NAME}" || true)

if [ -z "${NOTIFICATION_EXISTS}" ]; then
    gcloud storage buckets notifications create "gs://${BUCKET_NAME}" \
        --topic="${TOPIC_NAME}" \
        --event-types=OBJECT_FINALIZE
    echo "Notification trigger created for gs://${BUCKET_NAME}."
else
    echo "Notification trigger for gs://${BUCKET_NAME} already exists."
fi

echo "========================================================"
echo "Deployment completed successfully!"
echo "========================================================"
echo "Bucket to upload files: gs://${BUCKET_NAME}"
echo "BigQuery Table to view metadata: ${PROJECT_ID}.${BQ_DATASET}.${BQ_TABLE}"
echo "Cloud Run Service URL: ${SERVICE_URL}"
echo "========================================================"
