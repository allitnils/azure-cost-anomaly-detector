"""
detect.py — ingest Azure cost data, detect anomalies, and fire alerts.
"""
import json
import os
import sys
from datetime import date, timedelta

import pandas as pd
import requests
from azure.identity import ClientSecretCredential
from azure.mgmt.costmanagement import CostManagementClient
from azure.mgmt.costmanagement.models import (
    QueryDefinition, QueryTimePeriod, QueryDataset,
    QueryAggregation, QueryGrouping, TimeframeType,
)
from dotenv import load_dotenv
from scipy import stats

load_dotenv()

SUBSCRIPTION_ID = os.environ["AZURE_SUBSCRIPTION_ID"]
TENANT_ID       = os.environ["AZURE_TENANT_ID"]
CLIENT_ID       = os.environ["AZURE_CLIENT_ID"]
CLIENT_SECRET   = os.environ["AZURE_CLIENT_SECRET"]
WEBHOOK_URL     = os.environ.get("LOGIC_APP_WEBHOOK_URL", "")
Z_THRESHOLD     = float(os.environ.get("ALERT_THRESHOLD_ZSCORE", 2.5))
IQR_MULTIPLIER  = float(os.environ.get("ALERT_THRESHOLD_IQR", 1.5))
LOOKBACK_DAYS   = int(os.environ.get("LOOKBACK_DAYS", 30))


def get_cost_client() -> CostManagementClient:
    cred = ClientSecretCredential(TENANT_ID, CLIENT_ID, CLIENT_SECRET)
    return CostManagementClient(cred)


def fetch_daily_costs(client: CostManagementClient, dimension: str) -> pd.DataFrame:
    """Fetch daily cost data grouped by a cost dimension (e.g. ResourceGroup, ServiceName)."""
    end   = date.today() - timedelta(days=1)          # yesterday (most recent complete day)
    start = end - timedelta(days=LOOKBACK_DAYS - 1)

    scope  = f"/subscriptions/{SUBSCRIPTION_ID}"
    params = QueryDefinition(
        type="ActualCost",
        timeframe=TimeframeType.CUSTOM,
        time_period=QueryTimePeriod(from_property=start, to=end),
        dataset=QueryDataset(
            granularity="Daily",
            aggregation={"totalCost": QueryAggregation(name="PreTaxCost", function="Sum")},
            grouping=[QueryGrouping(type="Dimension", name=dimension)],
        ),
    )

    result = client.query.usage(scope=scope, parameters=params)

    rows = []
    cols = [c.name for c in result.columns]
    for row in result.rows:
        rows.append(dict(zip(cols, row)))

    df = pd.DataFrame(rows)
    if df.empty:
        return df

    df.columns = [c.lower() for c in df.columns]
    df = df.rename(columns={"pretaxcost": "cost", "usagedate": "date", dimension.lower(): "group"})
    df["date"] = pd.to_datetime(df["date"], format="%Y%m%d")
    df["cost"] = df["cost"].astype(float)
    return df


def detect_anomalies(df: pd.DataFrame, dimension: str) -> list[dict]:
    """Z-score + IQR dual-method anomaly detection on the latest day's cost per group."""
    today_costs = df[df["date"] == df["date"].max()]
    anomalies = []

    for group, group_df in df.groupby("group"):
        history = group_df.sort_values("date")
        if len(history) < 7:
            continue

        baseline = history.iloc[:-1]["cost"]  # all days except today
        today_row = today_costs[today_costs["group"] == group]
        if today_row.empty:
            continue
        today_cost = today_row["cost"].values[0]

        z = float(stats.zscore(list(baseline) + [today_cost])[-1])
        q1, q3 = baseline.quantile(0.25), baseline.quantile(0.75)
        iqr = q3 - q1
        upper_fence = q3 + IQR_MULTIPLIER * iqr

        is_anomaly = abs(z) > Z_THRESHOLD or today_cost > upper_fence
        if is_anomaly:
            severity = "critical" if abs(z) > Z_THRESHOLD * 1.5 else "high"
            anomalies.append({
                "dimension": dimension,
                "value": group,
                "date": str(df["date"].max().date()),
                "cost_usd": round(today_cost, 2),
                "baseline_mean": round(float(baseline.mean()), 2),
                "z_score": round(z, 3),
                "severity": severity,
            })

    return anomalies


def send_alert(anomalies: list[dict]) -> None:
    if not WEBHOOK_URL or not anomalies:
        return

    lines = [f"- **{a['value']}** ({a['dimension']}): ${a['cost_usd']:,.2f} (baseline ${a['baseline_mean']:,.2f}, z={a['z_score']}, {a['severity'].upper()})"
             for a in anomalies]
    body = {
        "title": f"⚠️ Azure Cost Anomalies Detected ({len(anomalies)})",
        "text": "\n".join(lines),
    }

    try:
        resp = requests.post(WEBHOOK_URL, json=body, timeout=10)
        resp.raise_for_status()
        print(f"Alert sent ({len(anomalies)} anomalies)")
    except requests.RequestException as e:
        print(f"WARN: Alert delivery failed: {e}", file=sys.stderr)


def main() -> None:
    client = get_cost_client()
    dimensions = ["ResourceGroup", "ServiceName"]
    all_anomalies: list[dict] = []
    total_today = 0.0
    dims_checked = 0

    for dim in dimensions:
        print(f"Fetching costs by {dim}...")
        df = fetch_daily_costs(client, dim)
        if df.empty:
            print(f"  No data for {dim}")
            continue

        dims_checked += df["group"].nunique()
        if dim == "ResourceGroup":
            latest = df[df["date"] == df["date"].max()]
            total_today = float(latest["cost"].sum())

        anomalies = detect_anomalies(df, dim)
        print(f"  {len(anomalies)} anomaly/ies detected in {dim}")
        all_anomalies.extend(anomalies)

    result = {
        "run_date": str(date.today()),
        "anomalies": all_anomalies,
        "total_spend_today": round(total_today, 2),
        "dimensions_checked": dims_checked,
    }

    output_path = "output/anomaly_report.json"
    os.makedirs("output", exist_ok=True)
    with open(output_path, "w") as f:
        json.dump(result, f, indent=2)

    print(f"\nReport written to {output_path}")
    print(f"Total spend today : ${total_today:,.2f}")
    print(f"Anomalies found   : {len(all_anomalies)}")

    if all_anomalies:
        send_alert(all_anomalies)
        sys.exit(1)   # non-zero exit useful for CI/cron alerting


if __name__ == "__main__":
    main()
