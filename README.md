# azure-cost-anomaly-detector

Monitors Azure infrastructure spend daily, detects statistical cost anomalies, and alerts before overruns compound across billing cycles.

## How it works

1. **Ingest** — pulls daily cost data from the Azure Cost Management API, grouped by resource group and service
2. **Detect** — applies Z-score and IQR anomaly detection on a rolling 30-day window per cost dimension
3. **Alert** — routes anomalies to Teams and email via Azure Logic Apps, with cost attribution context
4. **Report** — writes a JSON summary consumable by Power BI or Grafana

## Requirements

```
python >= 3.10
azure-identity >= 1.15
azure-mgmt-costmanagement >= 4.0
pandas >= 2.1
scipy >= 1.11
requests >= 2.31
python-dotenv >= 1.0
```

Install:

```bash
pip install -r requirements.txt
```

## Configuration

Copy `.env.example` to `.env` and fill in your values:

```bash
cp .env.example .env
```

```env
AZURE_SUBSCRIPTION_ID=xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx
AZURE_TENANT_ID=xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx
AZURE_CLIENT_ID=xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx
AZURE_CLIENT_SECRET=your-client-secret
LOGIC_APP_WEBHOOK_URL=https://prod-xx.australiaeast.logic.azure.com/...
ALERT_THRESHOLD_ZSCORE=2.5
ALERT_THRESHOLD_IQR=1.5
LOOKBACK_DAYS=30
```

## Usage

Run manually:

```bash
python src/detect.py
```

Schedule daily via Azure Automation or cron:

```bash
0 8 * * * /usr/bin/python3 /opt/azure-cost-anomaly-detector/src/detect.py >> /var/log/cost-anomaly.log 2>&1
```

## Output

```json
{
  "run_date": "2026-06-15",
  "anomalies": [
    {
      "dimension": "ResourceGroup",
      "value": "ACG-DataPlatform-Prod-RG",
      "date": "2026-06-14",
      "cost_usd": 847.23,
      "baseline_mean": 312.10,
      "z_score": 3.41,
      "severity": "high"
    }
  ],
  "total_spend_today": 4821.67,
  "dimensions_checked": 18
}
```

## Required Azure permissions

The service principal needs `Cost Management Reader` on the target subscription.

```bash
az role assignment create \
  --assignee <client-id> \
  --role "Cost Management Reader" \
  --scope /subscriptions/<subscription-id>
```

## Licence

MIT
