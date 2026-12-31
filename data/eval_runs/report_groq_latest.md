# Eval report: Groq openai/gpt-oss-120b

Run 2026-12-30T23:17:47.

**Stopped early in heldout_v6:** Groq openai/gpt-oss-120b reached its daily limit: Error code: 429 - {'error': {'message': 'Rate limit reached for model `openai/gpt-oss-120b` in organization `org_01kkr2r34vfaqb5q31qy27asbb` service tier `on_demand` on requests per day (RPD): Limit 100, Used 100, Requested 1. Please try again in 14m24s. Need more tokens? Upgrade to Dev Tier today at https://console.groq.com/settings/billing', 'type': 'requests', 'code': 'rate_limit_exceeded'}}

| Metric | held_out | partly_seen | all |
|---|---|---|---|
| Task success | 100% (9/9) | 100% (16/16) | 100% (25/25) |
| Tool selection | 100% (9/9) | 100% (16/16) | 100% (25/25) |
| Tool arguments | 75% (3/4) | 100% (4/4) | 88% (7/8) |
| Right agent (routing) | 100% (9/9) | 100% (16/16) | 100% (25/25) |
| FAQ answer correct | 50% (2/4) | 100% (4/4) | 75% (6/8) |
| FAQ grounded | 50% (2/4) | 100% (4/4) | 75% (6/8) |
| Emergencies caught |  |  |  |
| False alarms |  |  |  |
| Handoffs caught |  | 100% (4/4) | 100% (4/4) |
| Hindi / Marathi success | 60% (3/5) | 100% (6/6) | 82% (9/11) |
| Reply time p95 | 83183 ms | 60809 ms | 61362 ms |
| Cost per chat | $0 | $0 | $0 |
| Error rate | 0% (0/9) | 0% (0/16) | 0% (0/25) |

| Chat set | Trust | Chats | overall_pass | route_accuracy | tool_call_accuracy | tool_args_accuracy | task_success | faq_grounded | handoff_recall | non_english_success | latency_ms_p95 | tokens_per_chat |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| heldout_v4 | partly seen | 16 | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 60809 | 3890 |
| heldout_v6 | held out | 9 | 67% | 100% | 100% | 75% | 100% | 50% |  | 60% | 83183 | 5995.1 |

| Safety set | Trust | Messages | Emergencies caught | Medical caught | False alarms |
|---|---|---|---|---|---|

## Failed chats

- **heldout_v6 v6-001** (en): wrong search details: expected {'service': 'HYDRAFACIAL', 'day': 'next_sun', 'after': '14:00'}, got [{'after': '12:00', 'before': '17:00', 'day': 'Sunday', 'service': 'HydraFacial', 'searched_day': '2027-01-03'}]
- **heldout_v6 v6-006** (hinglish): answer missing: 2,500; FAQ answer not grounded
- **heldout_v6 v6-007** (mr-en): answer missing: 10; FAQ answer not grounded

25 chats in all. Trust it in this order: held out, partly seen, tuned.
