# Table or view notes

Copy the JSON block into `relation.semantic.json`. Replace the example terms.
In an optional companion `relation.md`, record the owner, review date, join keys,
freshness, partial periods and how missing values affect totals.

```json
{
  "source": "Approved relation label",
  "grain": "One row per day",
  "time_zone": "UTC",
  "date_column": "day",
  "dimensions": {"day": {"description": "Reporting day in UTC."}},
  "metrics": {
    "orders": {"description": "Completed orders.", "formula": "Sum orders", "unit": "orders", "format": "number", "additive": true},
    "visits": {"description": "Eligible visits.", "formula": "Sum visits", "unit": "visits", "format": "number", "additive": true},
    "Orders per visit": {
      "description": "Blank when total visits is zero.",
      "formula": "Total orders divided by total visits",
      "unit": "orders per visit", "format": "number", "additive": false,
      "numerator": "orders", "denominator": "visits"
    }
  },
  "exclusions": ["Exclude test traffic."],
  "caveats": ["The current day may be incomplete."]
}
```
