"""Pilot acceptance tests on SEC-style language.

Tests require the same installed spaCy model as the validated baseline.
No network access or live SEC data. Full-exhibit comparison follows.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"code"))
from parsers.sec_semantic_dependency import extract_semantic_candidates

TSS=("On December 31, 2013, the Company acquired 100% of the shares of "
     "Netherlands based Total Specific Solutions (TSS) B.V.")
WIDE=("On February 23, 2023, the Company purchased 100% of the shares of "
      "WideOrbit, a US-based vertical market software provider.")
MINORITY=("The Minority Owners acquired 33.29% of the voting interests in "
          "Constellation Software Netherlands Holdings Cooperatief U.A.")
NEGATIVES=(
    "We seek acquisitions that provide software solutions to the public sector. "
    "Our products were purchased by customers. "
    "The directors purchased unsecured floating rate debentures. "
    "The subsidiaries include WideOrbit LLC and Total Specific Solutions B.V. "
    "The Company may acquire new software businesses in the future."
)

class SemanticDependencyPilotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import spacy
            cls.nlp=spacy.load("en_core_web_sm")
        except (ImportError,OSError) as exc:
            raise unittest.SkipTest(f"Install validated spaCy model: {exc}")
    def test_positive_source_sentences_are_candidates_or_explicit_failures(self):
        # V1 is an experimental parser. Do not put green bars on invented
        # event counts: require both real target strings to be present in
        # candidate output; a miss must fail and drive parser improvement.
        rows=extract_semantic_candidates(TSS+" "+WIDE,nlp=self.nlp)
        targets=" ".join(" ".join(x["target_candidates"]) for x in rows).lower()
        self.assertIn("wideorbit",targets)
        self.assertIn("total specific solutions",targets)
        self.assertTrue(all(x["review_status"]=="REVIEW" and not x["pivot_eligible"] for x in rows))
    def test_non_ma_negatives_do_not_create_events(self):
        rows=extract_semantic_candidates(NEGATIVES,nlp=self.nlp)
        self.assertEqual(rows,[])
    def test_minority_transaction_requires_separate_classification(self):
        rows=extract_semantic_candidates(MINORITY,nlp=self.nlp)
        # Never label ownership as 100%; minority stake must be retained
        # separately if any candidate is detected.
        self.assertTrue(all(x["ownership_percentage"]!="100%" for x in rows))

if __name__=="__main__":
    unittest.main()


class PrimaryTargetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import spacy
            cls.nlp=spacy.load("en_core_web_sm")
        except Exception as exc:  # pragma: no cover
            raise unittest.SkipTest(f"spaCy model unavailable: {exc}")

    def _primary(self,text):
        rows=extract_semantic_candidates(text,nlp=self.nlp)
        self.assertEqual(len(rows),1,rows)
        return rows[0]

    def test_tss_primary_target_survives_descriptor_misparse(self):
        row=self._primary(TSS)
        self.assertEqual(row["primary_target"],"Total Specific Solutions (TSS) B.V.")
        self.assertEqual(row["reported_date"],"December 31, 2013")
        self.assertEqual(row["review_status"],"REVIEW")
        self.assertFalse(row["asm_scope_authorized"])

    def test_wideorbit_primary_target_excludes_appositive(self):
        row=self._primary(WIDE)
        self.assertEqual(row["primary_target"],"WideOrbit")
        self.assertEqual(row["reported_date"],"February 23, 2023")


class SignalTierTests(unittest.TestCase):
    """Real Constellation F-7 EX-2.1 sentence shapes (2026-12-11 run)."""
    @classmethod
    def setUpClass(cls):
        try:
            import spacy
            cls.nlp=spacy.load("en_core_web_sm")
        except Exception as exc:  # pragma: no cover
            raise unittest.SkipTest(f"spaCy model unavailable: {exc}")

    def _tiers(self,text):
        return [r["signal_tier"] for r in extract_semantic_candidates(text,nlp=self.nlp)]

    def test_dated_completed_purchases_are_strong(self):
        self.assertEqual(self._tiers(TSS),["STRONG"])
        self.assertEqual(self._tiers(WIDE),["STRONG"])

    def test_call_option_is_conditional_not_strong(self):
        text=("Commencing at any time after December 31, 2023, CSI was entitled to "
              "exercise a call option to purchase all of the Minority Owners' interests "
              "in Constellation Software Netherlands Holdings Coop.")
        self.assertNotIn("STRONG",self._tiers(text))

    def test_strategy_prose_is_weak(self):
        text=("We sometimes acquire VMS businesses with declining revenue, concentrated "
              "customer bases, low relative market share and well-funded competitors.")
        self.assertTrue(all(t=="WEAK" for t in self._tiers(text)))

    def test_month_is_never_a_target(self):
        text=("Generally, one third of the Common Shares acquired pursuant to the plan "
              "will be released from escrow on the first business day in January.")
        for r in extract_semantic_candidates(text,nlp=self.nlp):
            self.assertNotEqual(r["primary_target"],"January")


class CompoundHeadTests(SignalTierTests):
    def test_compound_name_with_suffix_head_is_whole(self):
        rows=extract_semantic_candidates(MINORITY,nlp=self.nlp)
        self.assertEqual(rows[0]["primary_target"],
                         "Constellation Software Netherlands Holdings Cooperatief U.A.")


class HeadingLeakTests(SignalTierTests):
    def test_heading_before_predicate_is_not_primary_target(self):
        text=("Description of the Transaction and Acquisition Accounting On December 31, 2013, "
              "the Company acquired 100% of the shares of TSS for aggregate cash consideration.")
        rows=extract_semantic_candidates(text,nlp=self.nlp)
        self.assertTrue(rows)
        for r in rows:
            self.assertNotIn("Accounting",r["primary_target"] or "")


class MayMonthRegressionTests(SignalTierTests):
    def test_may_dated_acquisition_is_not_treated_as_modal(self):
        text=("On May 31, 2013, the Company acquired 100% of the shares of QuadraMed "
              "Corporation (“QuadraMed”) for aggregate cash consideration of $76,731.")
        rows=extract_semantic_candidates(text,nlp=self.nlp)
        strong=[r for r in rows if r["signal_tier"]=="STRONG"]
        self.assertEqual(len(strong),1,rows)
        self.assertEqual(strong[0]["primary_target"],"QuadraMed Corporation")
        self.assertEqual(strong[0]["reported_date"],"May 31, 2013")

    def test_real_modal_may_still_excluded(self):
        text="The Company may acquire 100% of the shares of Example Holdings Inc. in the future."
        self.assertEqual(extract_semantic_candidates(text,nlp=self.nlp),[])


class FinancingLanguageTests(SignalTierTests):
    def test_underwriting_and_generic_targets_are_never_announced_or_strong(self):
        for text in [
            "Each of the Selling Stockholders agrees, severally and not jointly, to sell to the several Underwriters, and each Underwriter agrees to purchase Additional Shares.",
            "Each Major Holder shall have twenty (20) days after any such notice is given to agree to purchase such Major Holder's pro rata share of New Securities.",
            "On May 1, 2020, the Company acquired 100% of the Additional Shares.",
        ]:
            for r in extract_semantic_candidates(text, nlp=self.nlp):
                self.assertNotIn(r["signal_tier"], {"STRONG", "ANNOUNCED"}, (text, r))

    def test_us_10k_month_year_phrasing_is_strong(self):
        for text, target in [("In April 2021, we acquired Alsid, which expanded our product offerings.", "Alsid"),
                             ("In October 2021, we acquired Accurics.", "Accurics"),
                             ("In June 2022, we acquired Bit Discovery, a leader in external attack surface management.", "Bit Discovery")]:
            rows = [r for r in extract_semantic_candidates(text, nlp=self.nlp) if r["signal_tier"] == "STRONG"]
            self.assertEqual([r["primary_target"] for r in rows], [target], text)

    def test_definitive_agreement_is_announced_with_full_name(self):
        rows = extract_semantic_candidates(
            "We entered into a definitive agreement to acquire Bit Discovery, Inc.", nlp=self.nlp)
        self.assertEqual([(r["signal_tier"], r["primary_target"]) for r in rows], [("ANNOUNCED", "Bit Discovery, Inc.")])

    def test_accounting_line_items_are_not_companies(self):
        for text in ["In 2022, we acquired intangible assets of $4 million.",
                     "In April 2021, we acquired Property and Equipment from a vendor."]:
            for r in extract_semantic_candidates(text, nlp=self.nlp):
                self.assertNotEqual(r["signal_tier"], "STRONG", (text, r))


class PrecisionGuardTests(SignalTierTests):
    def _strong(self, text):
        return [r for r in extract_semantic_candidates(text, nlp=self.nlp) if r["signal_tier"] in ("STRONG", "ANNOUNCED")]

    def test_procurement_and_own_stock_purchases_are_not_deals(self):
        for text in [
            "During the year ended January 31, 2018, the Company purchased goods and services totaling $0.4 million from certain investors and Directors.",
            "In September 2018, an entity affiliated with HSBC Securities (USA) Inc. purchased 425,238 shares of our Series E redeemable convertible preferred stock.",
            "In October 2018, shares of our Class B common stock were purchased pursuant to a third-party tender offer for aggregate proceeds of $37.6 million.",
        ]:
            self.assertEqual(self._strong(text), [], text)

    def test_nearest_name_wins_over_appositive(self):
        rows = self._strong("Earlier today we announced that CrowdStrike has agreed to acquire Zscaler, the pioneer of Zero Trust Secure Access Service Edge (SASE).")
        self.assertEqual([r["primary_target"] for r in rows], ["Zscaler"])

    def test_markup_is_never_a_name(self):
        from parsers.sec_semantic_dependency import _generic_name
        self.assertTrue(_generic_name("Fact</signatureName"))
