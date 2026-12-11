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
