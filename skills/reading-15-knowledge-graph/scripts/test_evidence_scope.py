"""Independent synthetic optics and statistics regressions for relation evidence."""

import unittest

from evidence import check_numbers, has_hedge, relation_evidence_issues


def issues(subject, obj, quote, relation="increases", **scope):
    args = {"polarity": "affirmative", "strength": "direct_author_evidence", **scope}
    return {i["code"]: i["severity"] for i in relation_evidence_issues(subject, relation, obj, quote, **args)}


class EvidenceScopeTests(unittest.TestCase):
    def test_scientific_and_epistemic_potential(self):
        for term in ("zeta potential", "electric potential", "action potential", "reduction potential",
                     "electrode potential", "potential energy", "potential difference", "potential of 4 mV"):
            with self.subTest(term=term):
                self.assertFalse(has_hedge("We measured the " + term + "."))
        for text in ("A potential explanation was sampling variation.", "Potential drift sources include vibration.",
                     "The electric potential may vary.", "Increasing the potential difference could reduce noise."):
            with self.subTest(text=text):
                self.assertTrue(has_hedge(text))

    def test_qualifiers_belong_to_specific_clause(self):
        quote = "Filter A increased contrast, whereas Filter B did not increase contrast."
        self.assertFalse(issues("Filter A", "contrast", quote))
        self.assertIn("negation_dropped", issues("Filter B", "contrast", quote))
        self.assertFalse(issues("Filter B", "contrast", quote, polarity="negative", strength="negative_evidence"))
        self.assertIn("negation_added", issues("Filter A", "contrast", quote, polarity="negative"))
        self.assertFalse(issues("Filter A", "contrast", "Without precomputation, Filter A increased contrast."))
        # A negative-direction predicate and a grammatically negated claim differ.
        self.assertIn("negation_dropped", issues("Filter B", "scatter", "Filter B did not decrease scatter.", "decreases"))

    def test_attribution_and_clipped_modal_quote(self):
        short = "Filter A increased contrast"
        cited = "Previous work reported that Filter A increased contrast."
        self.assertIn("attribution_dropped", issues("Filter A", "contrast", short, source_text=cited))
        self.assertFalse(issues("Filter A", "contrast", short, source_text=cited, strength="prior_work_citation"))
        guessed = "The authors suggest that Filter A increased contrast."
        self.assertIn("hedge_dropped", issues("Filter A", "contrast", short, source_text=guessed))
        self.assertFalse(issues("Filter A", "contrast", short, source_text=guessed, strength="indirect_speculation"))
        self.assertFalse(issues("Filter A", "contrast", "We observed that Filter A increased contrast."))

    def test_genuine_modality_and_nonmeasurement(self):
        q = "Low current may increase the electrode potential."
        self.assertIn("hedge_dropped", issues("low current", "electrode potential", q))
        self.assertFalse(issues("low current", "electrode potential", q, strength="indirect_speculation"))
        q = "We did not measure whether Filter A increased contrast."
        self.assertIn("outcome_unreported", issues("Filter A", "contrast", q, polarity="negative"))

    def test_endpoint_and_clause_identity(self):
        q = "Filter A increased contrast; Filter B decreased noise."
        self.assertEqual(issues("Filter A", "noise", q)["relation_crosses_clauses"], "error")
        self.assertEqual(issues("Filter C", "contrast", q)["relation_endpoint_unsupported"], "error")
        self.assertFalse(issues("Filter A", "contrast", q))
        self.assertFalse(issues("reference filter", "contrast", q, subject_aliases=["Filter A"]))
        self.assertFalse(issues("Filter A", "contrast", "It increased contrast.",
                                source_text="Filter A was installed. It increased contrast."))
        self.assertEqual(issues("sensor architecture", "contrast", q)["relation_endpoint_unsupported"], "warning")

    def test_direction_and_association(self):
        active = "Filter A reduced scatter."
        passive = "Scatter was reduced by Filter A."
        for q in (active, passive):
            with self.subTest(q=q):
                self.assertFalse(issues("Filter A", "scatter", q, "decreases"))
                self.assertIn("relation_direction_mismatch", issues("scatter", "Filter A", q, "decreases"))
                self.assertIn("relation_direction_mismatch", issues("Filter A", "scatter", q))
        assoc = "Sampling rate was correlated with error variance."
        self.assertIn("association_promoted_to_cause", issues("sampling rate", "error variance", assoc, "causes"))
        self.assertFalse(issues("sampling rate", "error variance", assoc, "correlated_with"))

    def test_numeric_token_is_not_a_substring(self):
        self.assertEqual(check_numbers("The ratio was 2.", ["The ratio was 12."]), ["2"])
        self.assertEqual(check_numbers("The ratio was 12.", ["The ratio was 12.0."]), [])

    def test_condition_matches_the_same_observation(self):
        q = "At 80 K, Filter A increased contrast; at 90 K, Filter B increased contrast."
        self.assertFalse(issues("Filter A", "contrast", q, conditions=["80 K"]))
        self.assertIn("unsupported_condition", issues("Filter A", "contrast", q, conditions=["90 K"]))
        q = "Filter C reduced scatter under 12 mW illumination."
        self.assertIn("unit_mismatch", issues("Filter C", "scatter", q, "decreases", conditions=["12 MW"]))

    def test_correlative_pair_can_share_its_subject(self):
        quote = "Filter A not only tracks faster but converges to a better result than Filter B."
        self.assertFalse(issues("Filter A", "Filter B", quote, "outperforms"))
        independent = "Filter A not only improved timing but Filter B also increased contrast."
        self.assertIn("relation_crosses_clauses", issues("Filter A", "contrast", independent))


if __name__ == "__main__":
    unittest.main(verbosity=2)
