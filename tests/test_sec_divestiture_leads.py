import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from sec_divestiture_leads import scan_text


def names(text):
    return [(l["divested"], l["buyer"], l["kind"]) for l in scan_text(text)]


def test_core_patterns():
    assert names("On August 7, 2026, Yum! Brands completed the sale of Pizza Hut China to Yum China Holdings.") == [
        ("Pizza Hut China", "Yum China Holdings", "sale")]
    assert names("On January 3, 2017, we completed the spin-off of Park Hotels & Resorts Inc. and HGV.")[0][0] == "Park Hotels & Resorts Inc"
    assert names("The Company entered into a definitive agreement to sell LJS and A&W.")[0][0] == "LJS and A&W"


def test_noise_rejected():
    for t in ("we completed the sale of Series B Preferred Stock to investors.",
              "we completed the sale of Louisville to a developer.",
              "we completed the sale of Hilton Sydney. See Note 4",
              "we completed the spin-off of HGV.\n\n CD&A ROADMAP"):
        got = names(t)
        assert all(n[0] not in ("Series B Preferred Stock", "Louisville") and "See" not in n[0] and "CD&A" not in n[0] for n in got), (t, got)


def test_descriptor_business_kept():
    assert names('In 2016 we completed the spin-off of our China business (the "Separation").')[0][0] == "China business"
