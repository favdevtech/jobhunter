"""Regenerate employers_sample.xlsx: synthetic employers for demos and browser tests.

Run from apps/api: uv run python ../../tests/fixtures/workbooks/build_sample.py
The boards are invented. Do not run live collection against them.
"""

from pathlib import Path

from openpyxl import Workbook

HEADERS = [
    "company_name", "domain", "careers_url", "provider", "board_identifier",
    "headquarters", "industry", "size", "remote_policy", "hiring_countries", "b2b", "priority",
]
ROWS = [
    ["Synthetic GH Co", "gh.example.com", "https://boards.greenhouse.io/synthetic-gh",
     "greenhouse", "synthetic-gh", "Warsaw", "Software", "51-200", "Remote first", "PL, RO",
     "yes", "high"],
    ["Synthetic Lever Co", "lever.example.com", "https://jobs.eu.lever.co/synthetic-lever",
     "lever", "synthetic-lever", "Bucharest", "Fintech", "201-500", "", "", "", "standard"],
    ["Synthetic Ashby Co", "ashby.example.com", "https://jobs.ashbyhq.com/synthetic-ashby",
     "ashby", "synthetic-ashby", "Tallinn", "AI", "11-50", "Remote", "EE, BG, PL, RO", "no", "low"],
    ["Broken Row Ltd", "not a domain", "ftp://broken", "workday", "../x", "", "", "", "", "",
     "maybe", ""],
]

wb = Workbook()
ws = wb.active
ws.title = "Employers"
ws.append(HEADERS)
for row in ROWS:
    ws.append(row)
out = Path(__file__).with_name("employers_sample.xlsx")
wb.save(out)
print(out)
