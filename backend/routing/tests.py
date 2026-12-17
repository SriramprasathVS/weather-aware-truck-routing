"""Unit and API tests for risk engine, routing/weather services, and DRF endpoints."""

from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import requests
from django.test import SimpleTestCase
from rest_framework.test import APIClient

from .risk_engine import (
    classify_rain,
    classify_snow,
    classify_wind,
    compute_route_metrics,
    evaluate_checkpoint_risk,
    rank_routes,
)
from .services import (
    _parse_open_meteo_entry,
    fetch_three_routes,
    sample_checkpoints,
)


class RiskEngineTests(SimpleTestCase):
    def test_base_thresholds_continuous(self):
        # Wind boundaries
        self.assertEqual(classify_wind(24.99), 1)
        self.assertEqual(classify_wind(25.0), 2)
        self.assertEqual(classify_wind(34.99), 2)
        self.assertEqual(classify_wind(35.0), 3)
        self.assertEqual(classify_wind(44.99), 3)
        self.assertEqual(classify_wind(45.0), 4)
        self.assertEqual(classify_wind(54.99), 4)
        self.assertEqual(classify_wind(55.0), 5)

        # Rain boundaries
        self.assertEqual(classify_rain(0.09), 1)
        self.assertEqual(classify_rain(0.10), 2)
        self.assertEqual(classify_rain(0.25), 2)
        self.assertEqual(classify_rain(0.251), 3)
        self.assertEqual(classify_rain(0.50), 3)
        self.assertEqual(classify_rain(0.501), 4)
        self.assertEqual(classify_rain(1.00), 4)
        self.assertEqual(classify_rain(1.01), 5)

        # Snow boundaries
        self.assertEqual(classify_snow(0.49), 1)
        self.assertEqual(classify_snow(0.50), 2)
        self.assertEqual(classify_snow(1.00), 2)
        self.assertEqual(classify_snow(1.01), 3)
        self.assertEqual(classify_snow(2.00), 3)
        self.assertEqual(classify_snow(2.01), 4)
        self.assertEqual(classify_snow(3.00), 4)
        self.assertEqual(classify_snow(3.01), 5)

    def test_load_rules_upgrade_only(self):
        # 45 <= wind < 55 with >30k lbs -> No Travel (5)
        res_heavy = evaluate_checkpoint_risk(48.0, 0.0, 0.0, 35000)
        self.assertEqual(res_heavy["risk_score"], 5)
        self.assertEqual(res_heavy["risk_label"], "No Travel")
        self.assertIn("load_rule", res_heavy["triggered_by"])

        # Same wind with light load (<=30k) stays Severe (4)
        res_light = evaluate_checkpoint_risk(48.0, 0.0, 0.0, 25000)
        self.assertEqual(res_light["risk_score"], 4)
        self.assertEqual(res_light["risk_label"], "Severe")
        self.assertNotIn("load_rule", res_light["triggered_by"])

        # 35 <= wind < 45 with >40k lbs -> Severe (4)
        res_very_heavy = evaluate_checkpoint_risk(38.0, 0.0, 0.0, 45000)
        self.assertEqual(res_very_heavy["risk_score"], 4)
        self.assertIn("load_rule", res_very_heavy["triggered_by"])

        # Never downgrade: heavy snow (5) remains 5 even when wind is 38 and load is 45k
        res_no_downgrade = evaluate_checkpoint_risk(38.0, 0.0, 3.5, 45000)
        self.assertEqual(res_no_downgrade["risk_score"], 5)
        self.assertEqual(res_no_downgrade["triggered_by"], ["snow"])

    def test_route_metrics_and_recommendation_priority(self):
        checkpoints = [
            {"mile": 0.0, "risk_score": 1},
            {"mile": 50.0, "risk_score": 3},
            {"mile": 100.0, "risk_score": 1},
        ]
        metrics = compute_route_metrics(checkpoints, 100.0)
        segment_sum = sum(cp["segment_miles"] for cp in checkpoints)
        self.assertAlmostEqual(segment_sum, 100.0, places=2)
        self.assertAlmostEqual(metrics["low_miles"], 50.0, places=2)
        self.assertAlmostEqual(metrics["high_miles"], 50.0, places=2)
        self.assertAlmostEqual(metrics["avg_risk_score"], 2.0, places=3)

        routes = [
            {
                "id": "r1",
                "duration_minutes": 400.0,
                "metrics": {
                    "no_travel_miles": 10.0,
                    "severe_miles": 0.0,
                    "high_miles": 0.0,
                    "avg_risk_score": 1.2,
                },
            },
            {
                "id": "r2",
                "duration_minutes": 480.0,
                "metrics": {
                    "no_travel_miles": 0.0,
                    "severe_miles": 0.0,
                    "high_miles": 25.0,
                    "avg_risk_score": 1.4,
                },
            },
            {
                "id": "r3",
                "duration_minutes": 450.0,
                "metrics": {
                    "no_travel_miles": 0.0,
                    "severe_miles": 20.0,
                    "high_miles": 0.0,
                    "avg_risk_score": 1.3,
                },
            },
        ]
        ranked = rank_routes(routes)
        self.assertEqual([r["id"] for r in ranked], ["r2", "r3", "r1"])
        self.assertTrue(ranked[0]["is_recommended"])
        self.assertFalse(ranked[1]["is_recommended"])


class ServicesTests(SimpleTestCase):
    def test_checkpoint_sampling_and_eta(self):
        geom = [[39.7392, -104.9903], [40.5, -100.0], [41.8781, -87.6298]]
        dep = datetime(2026, 12, 18, 10, 0, 0, tzinfo=timezone.utc)
        cps = sample_checkpoints(geom, 100.0, 120.0, dep, 25)
        self.assertEqual(cps[0]["mile"], 0.0)
        self.assertEqual(cps[-1]["mile"], 100.0)
        self.assertEqual([cp["mile"] for cp in cps], [0.0, 25.0, 50.0, 75.0, 100.0])
        self.assertEqual(cps[0]["eta"], "2026-12-18T10:00:00Z")
        self.assertEqual(cps[2]["eta"], "2026-12-18T11:00:00Z")
        self.assertEqual(cps[-1]["eta"], "2026-12-18T12:00:00Z")

    def test_open_meteo_cm_snowfall_conversion(self):
        entry = {
            "hourly_units": {
                "wind_speed_10m": "mp/h",
                "rain": "inch",
                "snowfall": "cm",
            },
            "hourly": {
                "time": ["2026-12-18T10:00"],
                "wind_speed_10m": [20.0],
                "rain": [0.1],
                "snowfall": [2.54],
            },
        }
        series = _parse_open_meteo_entry(entry)
        dt = datetime(2026, 12, 18, 10, 0, tzinfo=timezone.utc)
        wind, rain, snow = series[dt]
        self.assertEqual(wind, 20.0)
        self.assertEqual(rain, 0.1)
        self.assertAlmostEqual(snow, 1.0, places=2)

    @patch("routing.services.requests.get")
    def test_osrm_coordinate_conversion_and_three_routes(self, mock_get):
        def fake_osrm(url, params=None, timeout=None):
            resp = MagicMock()
            resp.raise_for_status.return_value = None
            if ";" in url and url.count(";") == 1:
                # Primary call returns only 1 route; coordinates are [lng, lat]
                resp.json.return_value = {
                    "code": "Ok",
                    "routes": [
                        {
                            "distance": 160934.0,
                            "duration": 7200.0,
                            "legs": [{"summary": "I-80 E"}],
                            "geometry": {
                                "coordinates": [[-104.99, 39.74], [-96.0, 41.2], [-87.63, 41.88]]
                            },
                        }
                    ],
                }
            else:
                # Waypoint queries return distinct corridors
                wp_part = url.split(";")[1]
                wp_lng, wp_lat = [float(x) for x in wp_part.split(",")]
                dist = 180000.0 if wp_lat > 40.8 else 195000.0
                resp.json.return_value = {
                    "code": "Ok",
                    "routes": [
                        {
                            "distance": dist,
                            "duration": 8000.0,
                            "legs": [{"summary": "Alt Highway"}],
                            "geometry": {
                                "coordinates": [
                                    [-104.99, 39.74],
                                    [wp_lng, wp_lat],
                                    [-87.63, 41.88],
                                ]
                            },
                        }
                    ],
                }
            return resp

        mock_get.side_effect = fake_osrm
        routes, source = fetch_three_routes(
            {"name": "Denver, CO", "lat": 39.74, "lng": -104.99},
            {"name": "Chicago, IL", "lat": 41.88, "lng": -87.63},
        )
        self.assertEqual(len(routes), 3)
        self.assertEqual(source, "osrm")
        # Verify [lat, lng] conversion
        self.assertAlmostEqual(routes[0]["geometry"][0][0], 39.74, places=2)
        self.assertAlmostEqual(routes[0]["geometry"][0][1], -104.99, places=2)


class ApiEndpointTests(SimpleTestCase):
    def setUp(self):
        self.client = APIClient()

    def test_health_endpoint(self):
        response = self.client.get("/api/health/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_analyze_validation_error(self):
        response = self.client.post("/api/analyze/", {"origin": {}}, format="json")
        self.assertEqual(response.status_code, 400)

    @patch("routing.services.requests.get")
    def test_analyze_endpoint_with_fallback_weather(self, mock_get):
        # Force network failure so deterministic route & weather fallbacks activate cleanly
        mock_get.side_effect = requests.RequestException("Offline test")

        payload = {
            "origin": {"name": "Denver, CO", "lat": 39.7392, "lng": -104.9903},
            "destination": {"name": "Chicago, IL", "lat": 41.8781, "lng": -87.6298},
            "departure_time": "2026-12-18T10:00:00Z",
            "load_weight_lbs": 35000,
            "interval_miles": 25,
        }
        response = self.client.post("/api/analyze/", payload, format="json")
        self.assertEqual(response.status_code, 200)

        body = response.json()
        self.assertEqual(body["data_source"]["routing"], "fallback")
        self.assertEqual(body["data_source"]["weather"], "fallback")
        self.assertEqual(len(body["routes"]), 3)
        self.assertTrue(body["routes"][0]["is_recommended"])
        self.assertEqual(len(body["heatmap_hours"]), 49)
        self.assertEqual(body["heatmap_hours"][0]["hour_offset"], 0)
        self.assertEqual(body["heatmap_hours"][-1]["hour_offset"], 48)
        self.assertTrue(len(body["heatmap_hours"][0]["points"]) > 0)

