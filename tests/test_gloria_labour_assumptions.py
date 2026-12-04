import copy
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import build_gloria_labour_assumptions as api
import prepare_gloria_labour as labour_api


def employment_pair(country, source, group, employees, total, year=2020):
    return [dict(ref_area=country, source=source, indicator="EMP", sex="SEX_T",
                 classif1=status, classif2="ECO_ISIC4_" + group, time=str(year),
                 obs_value=str(value), best_source="1", obs_status="")
            for status, value in (("STE_AGGREGATE_EES", employees), ("STE_AGGREGATE_TOTAL", total))]


class GloriaLabourAssumptionTests(unittest.TestCase):
    def setUp(self):
        self.policy = json.loads(api.DEFAULT_POLICY.read_text(encoding="utf-8"))
        self.nodes = [dict(country=country, sector=sector, people="10", compensation_empe="20", mixed_income_net="8")
                      for country, sector in (("BRA", "1"), ("BRA", "120"), ("USA", "1"), ("XAM", "1"))]
        self.classification = [dict(sector="1", isic_sections="A"), dict(sector="120", isic_sections="S|T")]
        observed = employment_pair("BRA", "same-survey", "A", 20, 100)
        observed += employment_pair("BRA", "same-survey", "S", 25, 50)
        observed += employment_pair("BRA", "same-survey", "T", 1, 10)
        observed += employment_pair("BRA", "same-survey", "TOTAL", 50, 100)
        modelled = employment_pair("BRA", "model", "TOTAL", 75, 100)
        modelled += employment_pair("USA", "model", "TOTAL", 80, 100)
        weekly = [dict(ref_area="BRA", source="weekly-survey", sex="SEX_T", classif1="ECO_ISIC4_" + group,
                       time="2020", obs_value=str(value), best_source="1") for group, value in (("A", 30), ("TOTAL", 40))]
        oecd = [dict(REF_AREA="USA", TIME_PERIOD="2020", UNIT_MEASURE="H_Y_PS", HOURS_TYPE="ACTUAL",
                     WORKER_STATUS="_T", JOB_COVERAGE="_T", AGGREGATION_OPERATION="MEAN", OBS_VALUE="1000", UNIT_MULT="0")]
        self.sources = {api.SOURCE_IDS[0]: observed, api.SOURCE_IDS[1]: modelled,
                        api.SOURCE_IDS[2]: weekly, api.SOURCE_IDS[4]: oecd}

    def build(self, **options):
        return api.make_assumptions(self.nodes, self.classification, self.sources, 2020, self.policy, **options)

    def test_principal_fte_schedule_is_complete_but_never_labelled_observed_headcount(self):
        rows, metadata = self.build()
        self.assertEqual([row["hours_per_person"] for row in rows], ["2080"] * 4)
        self.assertEqual({row["hours_per_person_status"] for row in rows}, {"assumed"})
        self.assertEqual(metadata["people_unit"], "gloria_modelled_employment_unit")
        self.assertEqual(metadata["operational_source_employment"], "fte_proxy")
        self.assertEqual(metadata["hours_scope"], "modelled_annual_hours")
        self.assertTrue(metadata["summary"]["hours_complete"])
        labour, audit = labour_api.prepare_labour(self.nodes, rows, 2020, "0.5", "proportional")
        self.assertEqual(labour[0]["hours_total"], 20800)
        self.assertAlmostEqual(float(labour[0]["employees"]), 2)
        self.assertAlmostEqual(float(labour[0]["hours_employees"]), 4160)
        self.assertEqual(labour[0]["labour_income_total"], 24)
        self.assertEqual(audit["summary"]["complete"]["hours_total"], True)

    def test_same_source_section_ratios_mixed_pool_and_national_global_fallbacks(self):
        rows, metadata = self.build()
        self.assertAlmostEqual(float(rows[0]["employee_share"]), .2)
        self.assertAlmostEqual(float(rows[1]["employee_share"]), 26 / 60)
        self.assertAlmostEqual(float(rows[2]["employee_share"]), .8)
        self.assertAlmostEqual(float(rows[3]["employee_share"]), .2)
        levels = [entry["share_level"] for entry in metadata["row_provenance"]]
        self.assertEqual(levels, ["country_observed_section", "country_observed_pooled_sections",
                                  "country_ILO_modelled_national", "global_observed_section"])
        self.assertEqual({row["employee_share_status"] for row in rows}, {"imputed"})
        self.assertNotIn("XAM", metadata["global_pool_countries"])

    def test_headcount_proxy_uses_annualised_section_and_oecd_anchor_with_explicit_global_median(self):
        rows, metadata = self.build(scenario="headcount_proxy")
        self.assertEqual([float(row["hours_per_person"]) for row in rows], [1560, 2080, 1000, 1540])
        self.assertEqual(metadata["operational_source_employment"], "headcount_proxy")
        self.assertIsNone(metadata["hours_per_source_employment_unit"])
        self.assertEqual({row["hours_per_person_status"] for row in rows}, {"imputed"})
        # S|T has no employment-weighted mean-hour components: use national,
        # instead of an invented equal-weight average of two section means.
        self.assertEqual(metadata["row_provenance"][1]["hours_level"], "country_weekly_observed_total_x52")

    def test_explicit_parameter_fallbacks_and_sensitivities_are_independent(self):
        self.sources = {}
        rows, metadata = self.build(scenario="headcount_proxy", annual_hours=1760, fallback_share=.5, alpha=1)
        self.assertEqual({row["hours_per_person"] for row in rows}, {"1760"})
        self.assertEqual({row["employee_share"] for row in rows}, {"0.5"})
        self.assertEqual({row["employee_share_status"] for row in rows}, {"assumed"})
        self.assertEqual(metadata["prepare_arguments"]["mixed_income_labour_share"], "1")
        self.assertEqual(metadata["summary"]["share_levels"], {"explicit_fallback_parameter": 4})
        high, _ = self.build(annual_hours=2400)
        self.assertEqual({row["hours_per_person"] for row in high}, {"2400"})

    def test_no_cross_survey_pairs_no_temporal_carry_and_invalid_ratios_remain_fallbacks(self):
        split = employment_pair("BRA", "a", "A", 20, 100)
        split[1]["source"] = "b"
        profiles, _ = api.shares_from_rows(split, 2020)
        self.assertEqual(profiles, {})
        profiles, _ = api.shares_from_rows(employment_pair("BRA", "a", "A", 101, 100), 2020)
        self.assertEqual(profiles, {})
        profiles, _ = api.shares_from_rows(employment_pair("BRA", "a", "A", 20, 100, year=2019), 2020)
        self.assertEqual(profiles, {})
        with self.assertRaises(ValueError):
            api.shares_from_rows(split + split, 2020)

    def test_source_employment_is_frozen_evidence_is_resolvable_and_bad_config_fails(self):
        before = copy.deepcopy(self.nodes)
        rows, metadata = self.build()
        self.assertEqual(self.nodes, before)
        for row in metadata["row_provenance"]:
            self.assertIn(row["hours_evidence_ref"], metadata["evidence_registry"])
            self.assertIn(row["share_evidence_ref"], metadata["evidence_registry"])
        self.assertLess(len(metadata["evidence_registry"]), 2 * len(rows))
        for kwargs in (dict(annual_hours=0), dict(fallback_share=1.1), dict(alpha=-1), dict(scenario="observed")):
            with self.assertRaises(ValueError): self.build(**kwargs)
        self.nodes[0]["people"] = ""
        with self.assertRaisesRegex(ValueError, "cannot fabricate employment"): self.build()


if __name__ == "__main__":
    unittest.main()
