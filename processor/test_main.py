import sys
import base64
import json
import unittest
from unittest.mock import MagicMock

# 1. Create instances that will act as the clients
mock_storage_client = MagicMock()
mock_bq_client = MagicMock()
mock_bq_client.project = "project-e56bb67c-6f1c-4a60-95a"

# 2. Define mock modules and classes
class MockModule:
    pass

google_mod = MockModule()
cloud_mod = MockModule()
storage_mod = MockModule()
bigquery_mod = MockModule()

# Assign the client constructor mock returns
storage_mod.Client = MagicMock(return_value=mock_storage_client)
bigquery_mod.Client = MagicMock(return_value=mock_bq_client)

cloud_mod.storage = storage_mod
cloud_mod.bigquery = bigquery_mod
google_mod.cloud = cloud_mod

# 3. Inject mock modules into sys.modules
sys.modules['google'] = google_mod
sys.modules['google.cloud'] = cloud_mod
sys.modules['google.cloud.storage'] = storage_mod
sys.modules['google.cloud.bigquery'] = bigquery_mod

# 4. Now import main
import main


class TestProcessor(unittest.TestCase):
    def setUp(self):
        # Reset mocks before each test
        mock_storage_client.reset_mock()
        mock_bq_client.reset_mock()
        mock_bq_client.project = "project-e56bb67c-6f1c-4a60-95a"

    def test_simulate_ocr_invoice(self):
        text = "This is an invoice for billing amount due."
        word_count, tags = main.simulate_ocr(text, "invoice.txt")
        self.assertEqual(word_count, 8)
        self.assertIn("invoice", tags)
        self.assertIn("txt", tags)

    def test_simulate_ocr_resume(self):
        text = "My CV shows my skills and work experience."
        word_count, tags = main.simulate_ocr(text, "my_cv.pdf")
        self.assertIn("resume", tags)
        self.assertIn("pdf", tags)

    def test_simulate_ocr_no_matches(self):
        text = "Random words that do not match any standard category."
        word_count, tags = main.simulate_ocr(text, "random.txt")
        self.assertEqual(word_count, 9)
        self.assertEqual(tags, "txt")

    def test_handle_pubsub_message_success(self):
        # Setup mock GCS bucket & blob content
        mock_bucket = MagicMock()
        mock_blob = MagicMock()
        mock_blob.download_as_text.return_value = "Hello world! This is a report about my project."
        mock_bucket.blob.return_value = mock_blob
        mock_storage_client.bucket.return_value = mock_bucket
        
        # Setup mock BigQuery insert (returns empty list representing no errors)
        mock_bq_client.insert_rows_json.return_value = []
        
        # Create Flask test client
        client = main.app.test_client()
        
        # Craft Pub/Sub GCS event payload
        gcs_payload = {
            "bucket": "my-test-bucket",
            "name": "report.txt"
        }
        gcs_payload_b64 = base64.b64encode(json.dumps(gcs_payload).encode()).decode()
        
        pubsub_payload = {
            "message": {
                "data": gcs_payload_b64,
                "messageId": "12345"
            }
        }
        
        # Send HTTP POST to the local service endpoint
        response = client.post("/", json=pubsub_payload)
        
        # Verify response
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, {"status": "success", "file": "report.txt"})
        
        # Verify GCS client was used to download the file
        mock_storage_client.bucket.assert_called_with("my-test-bucket")
        mock_bucket.blob.assert_called_with("report.txt")
        mock_blob.download_as_text.assert_called_with(encoding="utf-8")
        
        # Verify BigQuery client was used to insert metadata
        mock_bq_client.insert_rows_json.assert_called_once()
        args, kwargs = mock_bq_client.insert_rows_json.call_args
        inserted_rows = args[1]
        self.assertEqual(len(inserted_rows), 1)
        self.assertEqual(inserted_rows[0]["filename"], "report.txt")
        self.assertEqual(inserted_rows[0]["word_count"], 9)
        self.assertIn("report", inserted_rows[0]["tags"])
        self.assertEqual(inserted_rows[0]["gcs_uri"], "gs://my-test-bucket/report.txt")

    def test_handle_pubsub_message_invalid_payload(self):
        client = main.app.test_client()
        
        # Send post request without "message" key
        response = client.post("/", json={"invalid": "payload"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("error", response.json)

if __name__ == "__main__":
    unittest.main()
