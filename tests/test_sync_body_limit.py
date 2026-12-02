"""Regression tests for request body size limits on EL AL sync vs general routes."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from backend.app.main import (
    MAX_BEACON_BODY_BYTES,
    MAX_JSON_BODY_BYTES,
    VacationPlannerTestClient,
    create_http_server,
)


class TestSyncRequestBodyLimit(unittest.TestCase):
    def test_large_elal_bonus_sync_payload_over_128kb_succeeds_while_other_limits_preserved(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "large_sync.db"
            rows = []
            for day_idx in range(1, 15):
                f_date = f"2027-05-{day_idx:02d}"
                for num in range(1, 35):
                    rows.append(
                        {
                            "destination_iata": "FCO",
                            "direction": "OUTBOUND" if num % 2 else "INBOUND",
                            "flight_number": f"LY{300 + num}",
                            "flight_date": f_date,
                            "economy_seats": "2+",
                            "premium_seats": 0,
                            "business_seats": 0,
                            "departure_time_local": "07:15",
                            "arrival_time_local": "10:00",
                            "SegmentRoute": "TLVFCO" if num % 2 else "FCOTLV",
                            "SegmentDepDate": f"{f_date}T00:00:00",
                            "SegmentDepTime": f"{f_date}T07:15:00",
                            "SegmentArrTime": f"{f_date}T10:00:00",
                            "FlightCarrier": "LY",
                            "FlightNumber": str(300 + num),
                            "RBD": "E",
                            "NewAvailability": "2+",
                        }
                    )
            sync_payload = {
                "origin": "TLV",
                "destinations": ["FCO"],
                "start_date": "2027-05-01",
                "end_date": "2027-05-14",
                "force_refresh": True,
                "rbd_payload": rows,
            }
            sync_bytes = json.dumps(sync_payload, ensure_ascii=False).encode("utf-8")
            self.assertGreater(len(sync_bytes), MAX_JSON_BODY_BYTES)

            # 1. TestClient accepts >128KB on /api/v1/elal-bonus/sync
            tc = VacationPlannerTestClient(db_path=db_path)
            r_tc = tc.post("/api/v1/elal-bonus/sync", json=sync_payload)
            self.assertEqual(r_tc.status_code, 200, r_tc.text)
            self.assertGreater(int(r_tc.json().get("records_synced", 0)), 0)

            # 2. Real HTTP server accepts >128KB on /api/v1/elal-bonus/sync
            #    while preserving 128KB on general routes and 2KB on analytics beacons.
            srv = create_http_server(host="127.0.0.1", port=0, db_path=db_path)
            port = int(srv.server_address[1])
            th = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
            th.start()
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            try:
                req_sync = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/v1/elal-bonus/sync",
                    data=sync_bytes,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with opener.open(req_sync, timeout=15.0) as resp:
                    self.assertEqual(resp.status, 200)
                    body = json.loads(resp.read().decode("utf-8"))
                    self.assertGreater(int(body.get("records_synced", 0)), 0)

                oversized_general = json.dumps({"pad": "x" * (MAX_JSON_BODY_BYTES + 2048)}).encode("utf-8")
                req_gen = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/v1/vacations/search",
                    data=oversized_general,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx_gen:
                    opener.open(req_gen, timeout=10.0)
                self.assertEqual(ctx_gen.exception.code, 413)

                oversized_beacon = json.dumps(
                    {"event_type": "page_visit", "metadata": {"pad": "x" * (MAX_BEACON_BODY_BYTES + 256)}}
                ).encode("utf-8")
                req_beacon = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/v1/analytics/events",
                    data=oversized_beacon,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx_beacon:
                    opener.open(req_beacon, timeout=10.0)
                self.assertEqual(ctx_beacon.exception.code, 413)
            finally:
                srv.shutdown()
                srv.server_close()


if __name__ == "__main__":
    unittest.main()
