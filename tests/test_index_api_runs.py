"""Gzip transfers use a real local HTTP server; no provider or cloud calls."""
import gzip
import hashlib
import json
import tempfile
import threading
import unittest
from argparse import Namespace
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import duckdb

from packs.indexing.lib.people import index_fingerprint
from packs.indexing.modal import api_runs, linkedin_modal_pipeline


class TransferTest(unittest.TestCase):
    def test_upload_and_download_round_trip(self):
        raw = b'name,profile\nJordan Bravo,"{}"\n' * 10000
        uploaded = []
        requests = []
        output = [gzip.compress(raw)]

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                requests.append(body)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({'upload_url': base + '/input', 'object': body['name']}).encode())

            def do_PUT(self):
                uploaded.append(self.rfile.read(int(self.headers['Content-Length'])))
                self.send_response(200)
                self.end_headers()

            def do_GET(self):
                requests.append(self.path)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(output[0])

        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        base = f'http://127.0.0.1:{server.server_port}'
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as directory, patch.object(api_runs, '_base', return_value=base), \
                    patch.object(api_runs, '_token', return_value='test'):
                source = Path(directory) / 'people.csv'
                source.write_bytes(raw)
                self.assertEqual(api_runs.upload(source, 'people.csv'), 'people.csv.gz')
                self.assertEqual(requests[0], {'name': 'people.csv.gz'})
                self.assertEqual(gzip.decompress(uploaded[0]), raw)
                target = Path(directory) / 'local-search.duckdb'
                target.write_bytes(b'previous index')
                self.assertEqual(api_runs.download('index', target.name, target), len(raw))
                self.assertEqual(target.read_bytes(), raw)
                self.assertEqual(target.with_name(target.name + '.bkup').read_bytes(), b'previous index')
                self.assertEqual(requests[-1], '/runs/index/files/local-search.duckdb.gz')
                output[0] = output[0][:-5]
                with self.assertRaises(EOFError):
                    api_runs.download('index', target.name, target)
                self.assertEqual(target.read_bytes(), raw)
                self.assertEqual(target.with_name(target.name + '.bkup').read_bytes(), b'previous index')
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_download_with_retry_recovers_after_stale_volume_read(self):
        stale = b"old-run-duckdb-payload"
        fresh = b"new-run-duckdb-payload-v2"
        fresh_artifact = {"bytes": len(fresh), "sha256": hashlib.sha256(fresh).hexdigest()}
        responses = [gzip.compress(stale), gzip.compress(fresh)]

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                payload = responses.pop(0) if len(responses) > 1 else responses[0]
                self.send_response(200)
                self.end_headers()
                self.wfile.write(payload)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        base = f"http://127.0.0.1:{server.server_port}"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as directory, patch.object(api_runs, "_base", return_value=base), \
                    patch.object(api_runs, "_token", return_value="test"), \
                    patch.object(api_runs.time, "sleep") as sleep:
                target = Path(directory) / "local-search.duckdb"
                target.write_bytes(b"existing-good")
                # Single-attempt download rejects stale digest and preserves existing file + cleans .tmp.
                with self.assertRaises(api_runs.StaleArtifactError):
                    api_runs.download(
                        "index",
                        target.name,
                        target,
                        expected_bytes=fresh_artifact["bytes"],
                        expected_sha256=fresh_artifact["sha256"],
                    )
                self.assertEqual(target.read_bytes(), b"existing-good")
                self.assertFalse(target.with_name(target.name + ".tmp").exists())
                # Reset responses so retry sees stale once then fresh.
                responses[:] = [gzip.compress(stale), gzip.compress(fresh)]
                written = api_runs.download_with_retry(
                    "index", target.name, target, artifact=fresh_artifact, backoff=(1.0, 2.0),
                )
                self.assertEqual(written, len(fresh))
                self.assertEqual(target.read_bytes(), fresh)
                self.assertEqual(target.with_name(target.name + ".bkup").read_bytes(), b"existing-good")
                sleep.assert_called_once_with(1.0)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_verify_duckdb_matches_manifest_and_cmd_index_people_retries_stale_db(self):
        def make_db(path: Path, profiles: int, positions: int) -> bytes:
            con = duckdb.connect(str(path))
            try:
                con.execute("CREATE TABLE local_person_profiles (id VARCHAR)")
                con.execute("CREATE TABLE local_people_positions (id VARCHAR)")
                for i in range(profiles):
                    con.execute("INSERT INTO local_person_profiles VALUES (?)", [f"p-{i}"])
                for i in range(positions):
                    con.execute("INSERT INTO local_people_positions VALUES (?)", [f"pos-{i}"])
            finally:
                con.close()
            return path.read_bytes()

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stale_bytes = make_db(root / "stale.duckdb", profiles=2, positions=4)
            fresh_bytes = make_db(root / "fresh.duckdb", profiles=3, positions=7)
            manifest_bytes = json.dumps({
                "status": "ok",
                "tables": {"local_person_profiles": 3, "local_people_positions": 7},
            }).encode()
            manifest_path = root / "check-manifest.json"
            manifest_path.write_bytes(manifest_bytes)
            self.assertIn("local_person_profiles=2 != manifest 3",
                          api_runs.verify_duckdb_matches_manifest(root / "stale.duckdb", manifest_path) or "")
            self.assertIsNone(api_runs.verify_duckdb_matches_manifest(root / "fresh.duckdb", manifest_path))

            people_csv = root / "people.csv"
            people_csv.write_text("id,full_name\n1,Jordan Bravo\n", encoding="utf-8")
            dest = root / "out"
            dest.mkdir()
            (dest / "local-search.duckdb").write_bytes(b"prior-db")
            (dest / "manifest.json").write_text('{"prior": true}', encoding="utf-8")

            # Serve manifest.json + stale DuckDB first, then fresh DuckDB on retry (even without status.artifacts).
            db_payloads = [gzip.compress(stale_bytes), gzip.compress(fresh_bytes)]

            class Handler(BaseHTTPRequestHandler):
                def log_message(self, *args):
                    pass

                def do_GET(self):
                    if self.path == "/runs/index":
                        self.send_response(404)
                        self.end_headers()
                        return
                    self.send_response(200)
                    self.end_headers()
                    if self.path.endswith("manifest.json.gz"):
                        self.wfile.write(gzip.compress(manifest_bytes))
                    else:
                        payload = db_payloads.pop(0) if len(db_payloads) > 1 else db_payloads[0]
                        self.wfile.write(payload)

            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            base = f"http://127.0.0.1:{server.server_port}"
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                args = Namespace(people_csv=str(people_csv), dest=str(dest), max_usd=10.0)
                with patch.object(api_runs, "_base", return_value=base), \
                        patch.object(api_runs, "_token", return_value="test"), \
                        patch.object(api_runs, "upload", return_value="people.csv.gz"), \
                        patch.object(api_runs, "start", return_value="index"), \
                        patch.object(linkedin_modal_pipeline, "watch_run", return_value={"status": "completed"}), \
                        patch.object(api_runs.time, "sleep") as sleep:
                    rc = linkedin_modal_pipeline.cmd_index_people(args)
                self.assertEqual(rc, 0)
                self.assertEqual((dest / "local-search.duckdb").read_bytes(), fresh_bytes)
                self.assertEqual((dest / "manifest.json").read_bytes(), manifest_bytes)
                self.assertTrue((dest / "people.sha256").is_file())
                self.assertEqual(sleep.call_count, 1)

                # When every retry still serves stale DuckDB, fail cleanly without touching existing files or people.sha256.
                (dest / "people.sha256").unlink()
                db_payloads[:] = [gzip.compress(stale_bytes)]
                with patch.object(api_runs, "_base", return_value=base), \
                        patch.object(api_runs, "_token", return_value="test"), \
                        patch.object(api_runs, "upload", return_value="people.csv.gz"), \
                        patch.object(api_runs, "start", return_value="index"), \
                        patch.object(linkedin_modal_pipeline, "watch_run", return_value={"status": "completed"}), \
                        patch.object(api_runs.time, "sleep"):
                    rc = linkedin_modal_pipeline.cmd_index_people(args)
                self.assertEqual(rc, 1)
                self.assertEqual((dest / "local-search.duckdb").read_bytes(), fresh_bytes)
                self.assertFalse((dest / "people.sha256").exists())
                self.assertFalse((dest / ".manifest.json.incoming").exists())
            finally:
                server.shutdown()
                server.server_close()
                thread.join()

    def test_download_and_upload_retry_transient_errors_but_not_403(self):
        raw = b"hello-resilient-transfer" * 500
        good_gz = gzip.compress(raw)
        get_outcomes = [(502, b"bad gateway"), (200, good_gz[:-5]), (200, good_gz)]
        put_codes = [503, 200]
        uploaded_bytes = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({"upload_url": base + "/put", "object": body["name"]}).encode())

            def do_PUT(self):
                data = self.rfile.read(int(self.headers["Content-Length"]))
                code = put_codes.pop(0) if put_codes else 200
                if code == 200:
                    uploaded_bytes.append(data)
                self.send_response(code)
                self.end_headers()

            def do_GET(self):
                code, payload = get_outcomes.pop(0) if get_outcomes else (403, b"forbidden")
                self.send_response(code)
                self.end_headers()
                self.wfile.write(payload)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        base = f"http://127.0.0.1:{server.server_port}"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as directory, patch.object(api_runs, "_base", return_value=base), \
                    patch.object(api_runs, "_token", return_value="test"), \
                    patch.object(api_runs.time, "sleep") as sleep:
                src = Path(directory) / "people.csv"
                src.write_bytes(raw)
                self.assertEqual(api_runs.upload(src, "people.csv", backoff=(1.0, 2.0)), "people.csv.gz")
                self.assertEqual(gzip.decompress(uploaded_bytes[0]), raw)
                self.assertEqual(sleep.call_count, 1)

                sleep.reset_mock()
                target = Path(directory) / "local-search.duckdb"
                written = api_runs.download_with_retry("index", target.name, target, backoff=(1.0, 2.0, 3.0))
                self.assertEqual(written, len(raw))
                self.assertEqual(target.read_bytes(), raw)
                self.assertEqual(sleep.call_count, 2)

                # Non-transient 403 fails immediately with zero retries.
                sleep.reset_mock()
                with self.assertRaises(api_runs.RunError) as ctx:
                    api_runs.download_with_retry("index", target.name, target, backoff=(1.0, 2.0))
                self.assertEqual(ctx.exception.status_code, 403)
                self.assertFalse(ctx.exception.transient)
                sleep.assert_not_called()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_cmd_index_people_reuses_completed_or_in_flight_matching_run(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            people_csv = root / "people.csv"
            people_csv.write_text("id,full_name\n1,Jordan Bravo\n", encoding="utf-8")
            fp = index_fingerprint(people_csv)
            dest = root / "out"
            args = Namespace(people_csv=str(people_csv), dest=str(dest), max_usd=10.0)

            # 1. Completed run with matching fingerprint: reuses without upload/start.
            completed_status = {"status": "completed", "input_fingerprint": fp}
            with patch.object(api_runs, "status", return_value=completed_status), \
                    patch.object(api_runs, "upload") as upload, \
                    patch.object(api_runs, "start") as start, \
                    patch.object(linkedin_modal_pipeline, "_download_index_artifacts", return_value=True) as dl:
                self.assertEqual(linkedin_modal_pipeline.cmd_index_people(args), 0)
            upload.assert_not_called()
            start.assert_not_called()
            dl.assert_called_once_with("index", completed_status, dest)
            self.assertEqual((dest / "people.sha256").read_text().strip(), fp)

            # 2. Fresh in-flight run with matching fingerprint: reattaches via watch_run.
            now_stamp = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
            running_status = {"status": "running", "input_fingerprint": fp, "updated_at": now_stamp}
            with patch.object(api_runs, "status", return_value=running_status), \
                    patch.object(api_runs, "upload") as upload, \
                    patch.object(api_runs, "start") as start, \
                    patch.object(linkedin_modal_pipeline, "watch_run", return_value=completed_status) as watch, \
                    patch.object(linkedin_modal_pipeline, "_download_index_artifacts", return_value=True):
                self.assertEqual(linkedin_modal_pipeline.cmd_index_people(args), 0)
            upload.assert_not_called()
            start.assert_not_called()
            watch.assert_called_once()

            # 3. Reused completed artifacts unusable: falls back cleanly to upload + start.
            with patch.object(api_runs, "status", return_value=completed_status), \
                    patch.object(api_runs, "upload", return_value="people.csv.gz") as upload, \
                    patch.object(api_runs, "start", return_value="index") as start, \
                    patch.object(linkedin_modal_pipeline, "watch_run", return_value=completed_status), \
                    patch.object(linkedin_modal_pipeline, "_download_index_artifacts", side_effect=[False, True]):
                self.assertEqual(linkedin_modal_pipeline.cmd_index_people(args), 0)
            upload.assert_called_once()
            start.assert_called_once()
