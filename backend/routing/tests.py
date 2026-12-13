from django.test import SimpleTestCase

from .risk import classify, rank_key


class RiskRuleTests(SimpleTestCase):
    def level(self, wind=0, rain=0, snow=0, load=20_000):
        return classify(wind, rain, snow, load)[0]

    def test_wind_bands_and_boundaries(self):
        self.assertEqual(self.level(wind=24.9), "Low")
        self.assertEqual(self.level(wind=25), "Moderate")
        self.assertEqual(self.level(wind=35), "High")
        self.assertEqual(self.level(wind=45), "Severe")
        self.assertEqual(self.level(wind=55), "No Travel")

    def test_rain_and_snow_bands(self):
        self.assertEqual(self.level(rain=0.10), "Moderate")
        self.assertEqual(self.level(rain=0.50), "Severe")
        self.assertEqual(self.level(rain=1.01), "No Travel")
        self.assertEqual(self.level(snow=0.5), "Moderate")
        self.assertEqual(self.level(snow=3.0), "Severe")
        self.assertEqual(self.level(snow=3.01), "No Travel")

    def test_load_rules(self):
        self.assertEqual(self.level(wind=50, load=30_001), "No Travel")
        self.assertEqual(self.level(wind=50, load=30_000), "Severe")
        self.assertEqual(self.level(wind=40, load=40_001), "Severe")
        self.assertEqual(self.level(wind=40, load=40_000), "High")
        self.assertEqual(self.level(wind=60, load=1_000), "No Travel")

    def test_worst_condition_wins(self):
        self.assertEqual(self.level(wind=10, rain=0.3, snow=0), "High")

    def test_ranking_prefers_safety_then_time(self):
        safe_slow = {"no_travel_miles": 0, "severe_miles": 0, "high_miles": 10,
                     "avg_risk": 0.4, "duration_hours": 12}
        risky_fast = {"no_travel_miles": 0, "severe_miles": 25, "high_miles": 0,
                      "avg_risk": 0.2, "duration_hours": 9}
        self.assertLess(rank_key(safe_slow), rank_key(risky_fast))
