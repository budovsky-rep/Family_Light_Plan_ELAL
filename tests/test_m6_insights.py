"""M6d Tests: User-Facing Data Insights, Cold-Start Fallback, k-Anonymity & Metro Symmetry."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
import tempfile
import unittest

from backend.app.cli.main import main as cli_main
from backend.app.main import VacationPlannerTestClient
from backend.app.schemas.domain import ElAlBonusAvailability


class TestM6Insights(unittest.TestCase):
    def test_cold_start_fallback_k_anonymity_blended_transition_and_metro_symmetry(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "m6_insights.db"
            client = VacationPlannerTestClient(db_path=db_path)

            # Pick a travel month 2 months from now so it always falls in the 12-month horizon
            now_d = datetime.now(UTC).date()
            target_d = (now_d.replace(day=15) + timedelta(days=62))
            ym = target_d.strftime("%Y-%m")
            f1_date = f"{ym}-10"
            f2_date = f"{ym}-12"

            client.router.repository.upsert_elal_bonus(
                [
                    ElAlBonusAvailability(
                        id=f"LY315_{f1_date}",
                        flight_number="LY315",
                        origin_iata="TLV",
                        destination_iata="LHR",
                        direction="OUTBOUND",
                        flight_date=f1_date,
                        departure_time_local="09:00",
                        arrival_time_local="12:30",
                        economy_award_seats=2,
                        economy_seats_is_two_plus=True,
                        economy_points_per_pax=18000,
                        source_url="https://www.elal.com/rbddataclients/#live",
                        expires_at="2029-01-01T00:00:00Z",
                    ),
                    ElAlBonusAvailability(
                        id=f"LY211_{f2_date}",
                        flight_number="LY211",
                        origin_iata="TLV",
                        destination_iata="LTN",
                        direction="OUTBOUND",
                        flight_date=f2_date,
                        departure_time_local="10:00",
                        arrival_time_local="13:30",
                        economy_award_seats=1,
                        economy_seats_is_two_plus=False,
                        economy_points_per_pax=16000,
                        source_url="https://www.elal.com/rbddataclients/#live",
                        expires_at="2029-01-01T00:00:00Z",
                    ),
                ]
            )

            # Rollup daily snapshots via CLI
            rc = cli_main(["--db-path", str(db_path), "rollup-insights", "--json"])
            self.assertEqual(rc, 0)

            # 1. Cold-Start Day 1: 0 usage_events -> LIVE_INVENTORY_ONLY
            r_cold = client.get("/api/v1/insights/overview?horizon_months=12&region=ALL")
            self.assertEqual(r_cold.status_code, 200, r_cold.text)
            self.assertIn("public, max-age=300", r_cold.headers.get("Cache-Control", ""))
            cold_data = r_cold.json()
            self.assertEqual(cold_data["data_basis"], "LIVE_INVENTORY_ONLY")
            self.assertEqual(len(cold_data["monthly_matrix"]), 12)
            # LON aggregates LHR + LTN into single canonical row (2 live flights, 1 two-plus)
            lon_rows = [r for r in cold_data["depletion_leaderboard"] if r["destination_iata"] == "LON"]
            self.assertEqual(len(lon_rows), 1)
            self.assertEqual(lon_rows[0]["live_flights"], 2)
            self.assertEqual(lon_rows[0]["two_plus_flights"], 1)

            # 2. Symmetric metro canonicalization on route-signal: LON == LHR == LTN
            sig_lon = client.get(f"/api/v1/insights/route-signal?destination=LON&month={ym}").json()
            sig_lhr = client.get(f"/api/v1/insights/route-signal?destination=LHR&month={ym}").json()
            sig_ltn = client.get(f"/api/v1/insights/route-signal?destination=LTN&month={ym}").json()
            self.assertEqual(sig_lon["destination_iata"], "LON")
            self.assertEqual(sig_lhr["destination_iata"], "LON")
            self.assertEqual(sig_ltn["destination_iata"], "LON")
            self.assertEqual(sig_lon["live_flights"], sig_lhr["live_flights"])
            self.assertEqual(sig_lon["live_flights"], sig_ltn["live_flights"])
            self.assertFalse(sig_lon["demand_meets_k"])

            # 3. Add 50 searches across 12 distinct visitors for LON/LHR + 3 visitors (<10) for ATH
            an = client.router.analytics_service
            today_str = now_d.isoformat()
            for i in range(12):
                vh = f"{i:032x}"
                for j in range(5):
                    an.record_event(
                        event_type="search_executed",
                        visitor_day_hash_override=vh,
                        event_date_override=today_str,
                        holiday_code="PESACH",
                        travel_month=ym,
                        destinations_list=["LON" if j % 2 == 0 else "LHR"],
                        is_zero_bonus_seats=True,
                    )
            for i in range(3):
                an.record_event(
                    event_type="search_executed",
                    visitor_day_hash_override=f"a{i:031x}",
                    event_date_override=today_str,
                    holiday_code="SUKKOT",
                    travel_month=ym,
                    destinations_list=["ATH"],
                    is_zero_bonus_seats=True,
                )

            client.router.insights_service.invalidate_cache()
            r_blend = client.get("/api/v1/insights/overview?horizon_months=12&region=ALL")
            self.assertEqual(r_blend.status_code, 200)
            blend_data = r_blend.json()
            self.assertEqual(blend_data["data_basis"], "BLENDED_DEMAND_AND_INVENTORY")

            # LON meets k>=10, ATH (<10 visitors) is suppressed
            sig_lon_k = client.get(f"/api/v1/insights/route-signal?destination=LHR&month={ym}&holiday=PESACH").json()
            sig_ath_k = client.get(f"/api/v1/insights/route-signal?destination=ATH&month={ym}").json()
            self.assertTrue(sig_lon_k["demand_meets_k"])
            self.assertTrue(sig_lon_k["has_signal"])
            self.assertEqual(sig_lon_k["signal_tier"], "PEAK_SCARCITY")
            self.assertFalse(sig_ath_k["demand_meets_k"])

            # 4. Reconciling sold-out flights increments bonus_inventory_snapshots.sold_out_events_count
            client.router.repository.reconcile_live_bonus_slices(
                [{"destinations": ["LHR"], "start_date": f"{ym}-01", "end_date": f"{ym}-28", "cabins": ["E"]}]
            )
            with client.router.repository.connection() as conn:
                sold_cnt = conn.execute(
                    "SELECT SUM(sold_out_events_count) FROM bonus_inventory_snapshots WHERE destination_iata = 'LHR' AND travel_month = ?",
                    (ym,),
                ).fetchone()[0]
                self.assertGreaterEqual(int(sold_cnt or 0), 1)

            # 5. SPA /insights page & Service Worker v4 + M6 static assets load cleanly
            self.assertEqual(client.get("/insights").status_code, 200)
            self.assertEqual(client.get("/src/m6_features.js").status_code, 200)
            self.assertEqual(client.get("/src/styles/m6_features.css").status_code, 200)
            sw_resp = client.get("/sw.js")
            self.assertEqual(sw_resp.status_code, 200)
            self.assertIn("family-vacation-planner-v4", sw_resp.text)
            self.assertIn("/admin/", sw_resp.text)
            self.assertIn("/share/", sw_resp.text)


if __name__ == "__main__":
    unittest.main()
