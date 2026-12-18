import json
import time
import urllib.request
import boto3

ddb = boto3.client("dynamodb", region_name="us-east-1")
INGEST_URL = "http://127.0.0.1:8080/api/ingest"
last_ts = {"zone1": 0, "zone2": 0}


def parse_ddb_val(attr):
    if "N" in attr:
        return float(attr["N"])
    if "S" in attr:
        return attr["S"]
    if "BOOL" in attr:
        return attr["BOOL"]
    return None


def main():
    print(f"LeafPulse DynamoDB Bridge polling LeafGuardTelemetry -> {INGEST_URL}", flush=True)
    while True:
        try:
            for zone in ("zone1", "zone2"):
                resp = ddb.query(
                    TableName="LeafGuardTelemetry",
                    KeyConditionExpression="#z = :v",
                    ExpressionAttributeNames={"#z": "zone"},
                    ExpressionAttributeValues={":v": {"S": zone}},
                    ScanIndexForward=False,
                    Limit=1,
                )
                items = resp.get("Items", [])
                if items:
                    item = items[0]
                    ts = int(item["ts"]["N"])
                    if ts > last_ts[zone]:
                        last_ts[zone] = ts
                        raw_map = item.get("payload", {}).get("M", item)
                        data = {"zone": zone}
                        for k, v in raw_map.items():
                            if k not in ("zone", "ts", "ttl"):
                                val = parse_ddb_val(v)
                                if val is not None:
                                    data[k] = val
                        req = urllib.request.Request(
                            INGEST_URL,
                            data=json.dumps(data).encode("utf-8"),
                            headers={"Content-Type": "application/json"},
                        )
                        urllib.request.urlopen(req, timeout=3)
                        print(f"[SYNCED {zone}] {data}", flush=True)
        except KeyboardInterrupt:
            print("Bridge stopped.")
            break
        except Exception as exc:
            print(f"[WARN] Bridge poll error: {exc}", flush=True)
        time.sleep(2)


if __name__ == "__main__":
    main()
