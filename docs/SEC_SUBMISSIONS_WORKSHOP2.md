# SEC submissions bootstrap — Workshop 2

**Status (2026-12-10):** Initial independent, offline importer and five
regression fixtures committed. User has **not yet run** these tests or live
Constellation import. This is additive to Workshop 1 and does not fix the
older M&A retriever's form restrictions.

## Why this matters

Local `sec_identity.sqlite` contained 1,545,479 total indexed filing rows,
**zero 2023 filings**, and **zero CIK 0001113678 filings** as measured by the
user. Existing `master.idx` coverage cannot therefore be treated as a
complete filing inventory. Keep it and reconcile with official SEC submissions
rather than discarding its historical provenance.

## Implementation

`code/sec_submissions_bootstrap.py` reads saved, official SEC submissions
`CIK##########.json` plus **all** older `filings.files[].name` continuation
pages. Missing pages, inconsistent array lengths and conflicting observations
fail closed. The importer records the raw original JSON hashes, original
source URLs, filing accession/form/date and primary-document observations
independently of `master.idx`. It seeds `corpus_filings` with no date/form
allowlist, leaving listing and document analysis states PENDING.

The SEC submissions API is a metadata source; document retrieval still
requires subsequent archive accession listing/document requests. All-source
coverage requires checking master.idx, older archives and access limitations.

## Real-source regression found (2026-12-10)

The first user run of the official Constellation submissions JSON failed in
`_records` because the `primaryDocument` metadata did not satisfy
`safe_filename()` (single-name archive path validation). This **should not
block filing inventory**: the field is only preserved as evidence and is not
used for a filesystem path or document URL in this importer. Commit
`b9c4a7c` preserves all string values verbatim (including unusual historical
names/relative paths); additional tests ensure fidelity. Path validation
remains mandatory downstream when resolving actual document URLs and archive
locations. **The fix awaits the user's local test and real-source rerun.**

## Test

```bash
git pull --ff-only
python3 -m unittest discover -s tests -p 'test_sec_submissions_bootstrap.py' -v
python3 -m unittest discover -s tests -p 'test_sec_corpus_manifest.py' -v
```

## Acquire SEC metadata (authorized SEC fair-access)

Use an identifying real `SEC_USER_AGENT`, respect the SEC's fair-access
guidance, handle HTTP 403/429 and retry appropriately. SEC metadata is at

`https://data.sec.gov/submissions/CIK0001113678.json`

and all named older pages at
`https://data.sec.gov/submissions/CIK0001113678-submissions-001.json` etc.
The main JSON declares the exact older page names: do not guess pages or
skip any because the first query returned some history.

A single user-managed Python download snippet (one request at a time,
throttled; source JSON never modified):

```bash
mkdir -p data/raw/sec_submissions/0001113678
export SEC_USER_AGENT="CorporateHelix_Research YOUR_REAL_EMAIL"

python3 - <<'PY'
import json, os, pathlib, time, urllib.request
root=pathlib.Path("data/raw/sec_submissions/0001113678")
root.mkdir(parents=True,exist_ok=True)
agent=os.environ.get("SEC_USER_AGENT","")
if not agent or "YOUR_REAL_EMAIL" in agent:
    raise SystemExit("Set SEC_USER_AGENT with your actual contact email.")
base="https://data.sec.gov/submissions/"
def download(name):
    if "/" in name or "\\\\" in name or ".." in name:
        raise ValueError("Unexpected SEC submissions filename")
    path=root/name
    if path.exists():
        return json.loads(path.read_bytes())
    req=urllib.request.Request(base+name,headers={
        "User-Agent":agent,"Accept-Encoding":"identity"})
    with urllib.request.urlopen(req,timeout=45) as res:
        raw=res.read()
    data=json.loads(raw)
    path.write_bytes(raw)
    print("Saved",name,len(raw),"bytes")
    time.sleep(0.25)
    return data
cik="0001113678"
main=download(f"CIK{cik}.json")
for ref in main["filings"]["files"]:
    download(ref["name"])
PY
```

This command is an interactive one-off bootstrap helper, **not** the final
resumable downloader. If you encounter a transient HTTP error, rerun
the command; previously saved files are reused.

## Import and inspect

```bash
python3 code/sec_submissions_bootstrap.py \
  --db data/processed/sec_corpus.sqlite \
  --cik 0001113678 \
  --main-json data/raw/sec_submissions/0001113678/CIK0001113678.json \
  --shard-dir data/raw/sec_submissions/0001113678 \
  --archive-dir data/raw/sec_corpus

python3 code/sec_corpus_manifest.py \
  --db data/processed/sec_corpus.sqlite coverage --cik 0001113678
```

This should recover 2023 filing metadata (including F-7 if SEC submissions
lists it) without waiting for missing master.idx snapshots. The output is
not a verified result until run on the user's machine.

## Follow-up

- Build a resumable, rate-limited SEC metadata/document fetcher with retries,
  source reconciliation and incremental refresh.
- Enumerate each accession's index.json and archive full original bytes.
- Process every supported text document with parser-version tracking.
- Verify the Constellation F-7 EX-2.1 known acquisition event extraction.
