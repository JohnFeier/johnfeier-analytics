import csv
import json
import time
import urllib.request
from pathlib import Path

# SEC requires a descriptive User-Agent with your name/org and contact email
USER_AGENT = "SophyxAnalytics/1.0 (john@johnfeier.com)"
TICKERS = ["MSFT", "AMZN", "GOOGL", "META", "ORCL"]

TAGS = {
    "operating_cash_flow": [
        "NetCashProvidedByUsedInOperatingActivities",
    ],
    "capex": [
        "PaymentsToAcquirePropertyPlantAndEquipment",
        "PaymentsToAcquireProductiveAssets",  # Amazon uses this alongside/instead of PP&E
    ],
    "operating_income": [
        "OperatingIncomeLoss",
    ],
    "depreciation": [
        "DepreciationDepletionAndAmortization",
        "DepreciationAndAmortization",
        "Depreciation",
    ],
}

OUT_JSON = Path("hyperscaler_xbrl.json")
OUT_CSV = Path("shadow_ledger.csv")


def sec_get(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def get_cik_map() -> dict[str, str]:
    data = sec_get("https://www.sec.gov/files/company_tickers.json")
    return {
        row["ticker"].upper(): str(row["cik_str"]).zfill(10)
        for row in data.values()
    }


def extract_facts(us_gaap: dict, candidate_tags: list[str], ticker: str) -> list[dict]:
    """Pull annual (10-K) and quarterly (10-Q) USD duration facts, deduplicated by period end."""
    for tag in candidate_tags:
        node = us_gaap.get(tag)
        if not node:
            continue
        usd_items = node.get("units", {}).get("USD", [])
        if not usd_items:
            continue

        rows = []
        for item in usd_items:
            form = item.get("form", "")
            if form not in ("10-K", "10-Q"):
                continue
            start = item.get("start")
            end = item.get("end")
            if not start or not end:
                continue
            rows.append({
                "ticker": ticker,
                "tag": tag,
                "form": form,
                "fy": item.get("fy"),
                "fp": item.get("fp"),
                "start": start,
                "end": end,
                "filed": item.get("filed"),
                "accn": item.get("accn"),
                "val": item.get("val"),
            })
        if rows:
            # Keep the most recently filed entry per (start, end, form)
            dedup = {}
            for r in sorted(rows, key=lambda x: x["filed"] or ""):
                dedup[(r["start"], r["end"], r["form"])] = r
            return list(dedup.values())
    return []


def main() -> None:
    print("Fetching SEC ticker -> CIK map...")
    cik_map = get_cik_map()
    time.sleep(0.25)

    all_records: list[dict] = []
    summary_by_ticker: dict[str, dict] = {}

    for ticker in TICKERS:
        cik = cik_map.get(ticker)
        if not cik:
            print(f"[SKIP] CIK not found for {ticker}")
            continue

        url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
        print(f"Fetching {ticker} (CIK {cik})...")
        facts = sec_get(url)
        us_gaap = facts.get("facts", {}).get("us-gaap", {})

        ticker_data: dict[str, list[dict]] = {}
        for metric, candidate_tags in TAGS.items():
            extracted = extract_facts(us_gaap, candidate_tags, ticker)
            # Keep only 2022 onward to match your 5-year radar window
            recent = [r for r in extracted if r["end"] >= "2022-01-01"]
            ticker_data[metric] = recent
            for r in recent:
                all_records.append({"metric": metric, **r})

        summary_by_ticker[ticker] = {
            "cik": cik,
            "entity_name": facts.get("entityName", ticker),
            "metrics": ticker_data,
        }
        time.sleep(0.25)  # Stay comfortably under 10 req/sec

    OUT_JSON.write_text(json.dumps(summary_by_ticker, indent=2), encoding="utf-8")

    fieldnames = ["ticker", "metric", "tag", "form", "fy", "fp", "start", "end", "filed", "accn", "val"]
    with OUT_CSV.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(sorted(all_records, key=lambda x: (x["ticker"], x["metric"], x["end"])))

    print(f"Done. Wrote {len(all_records)} rows to {OUT_CSV} and {OUT_JSON}.")


if __name__ == "__main__":
    main()
