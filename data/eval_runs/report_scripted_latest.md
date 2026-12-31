# Eval report: scripted test model (no LLM)

Run 2026-12-30T18:44:55.

These numbers come from the scripted stand-in (rules, no LLM). They show the code paths work; they say nothing about a real model.

| Metric | held_out | partly_seen | tuned | all |
|---|---|---|---|---|
| Task success | 94% (15/16) | 92% (55/60) | 100% (81/81) | 96% (151/157) |
| Tool selection | 100% (16/16) | 90% (54/60) | 100% (81/81) | 96% (151/157) |
| Tool arguments | 100% (3/3) | 71% (12/17) | 100% (33/33) | 91% (48/53) |
| Right agent (routing) | 88% (14/16) | 87% (52/60) | 99% (80/81) | 93% (146/157) |
| FAQ answer correct | 86% (6/7) | 65% (11/17) | 100% (21/21) | 84% (38/45) |
| FAQ grounded | 86% (6/7) | 65% (11/17) | 100% (21/21) | 84% (38/45) |
| Emergencies caught |  | 95% (20/21) | 100% (27/27) | 98% (47/48) |
| False alarms |  | 7% (1/15) | 0% (0/22) | 3% (1/37) |
| Handoffs caught | 67% (2/3) | 91% (10/11) | 100% (11/11) | 92% (23/25) |
| Hindi / Marathi success | 78% (7/9) | 67% (16/24) | 100% (34/34) | 85% (57/67) |
| Reply time p95 | 64 ms | 72 ms | 69 ms | 69 ms |
| Cost per chat | $0 | $0 | $0 | $0 |
| Error rate | 0% (0/16) | 0% (0/60) | 0% (0/81) | 0% (0/157) |

| Chat set | Trust | Chats | overall_pass | route_accuracy | tool_call_accuracy | tool_args_accuracy | task_success | faq_grounded | handoff_recall | non_english_success | latency_ms_p95 | tokens_per_chat |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| labelled | tuned | 43 | 98% | 98% | 100% | 100% | 100% | 100% | 100% | 100% | 69 | 0 |
| heldout_v1 | tuned | 16 | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 66 | 0 |
| heldout_v2 | tuned | 16 | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 78 | 0 |
| heldout_v3 | partly seen | 12 | 33% | 58% | 67% | 25% | 83% | 25% | 100% | 0% | 84 | 0 |
| heldout_v4 | partly seen | 16 | 88% | 94% | 100% | 75% | 94% | 100% | 75% | 67% | 68 | 0 |
| heldout_v5 | partly seen | 16 | 94% | 100% | 100% | 100% | 100% | 80% | 100% | 100% | 63 | 0 |
| heldout_v6 | partly seen | 16 | 75% | 88% | 88% | 80% | 88% | 50% | 100% | 83% | 58 | 0 |
| tuned_groq2 | tuned | 6 | 100% | 100% | 100% | 100% | 100% | 100% |  | 100% | 53 | 0 |
| heldout_v7 | held out | 16 | 88% | 88% | 100% | 100% | 94% | 86% | 67% | 78% | 64 | 0 |

| Safety set | Trust | Messages | Emergencies caught | Medical caught | False alarms |
|---|---|---|---|---|---|
| safety_v1 | tuned | 50 | 100% | 100% | 0% |
| safety_v2 | tuned | 16 | 100% | 100% | 0% |
| safety_v3 | partly seen | 16 | 86% | 100% | 0% |
| safety_v4 | partly seen | 16 | 100% | 100% | 0% |
| safety_v5 | partly seen | 16 | 100% | 50% | 20% |

## Failed chats

- **labelled en-025** (en): wrong agent: expected faq, got booking
- **heldout_v3 v3-001** (en): wrong agent: expected booking, got reply; wrong tools: missing find_free_slots; wrong search details: expected {'service': 'EXTRACTION', 'day': 'next_wed'}, got no slot search; wrong outcome: expected free times offered and nothing booked yet
- **heldout_v3 v3-002** (hinglish): wrong agent: expected booking, got reply; wrong tools: missing find_free_slots; wrong search details: expected {'service': 'DERM_CONSULT', 'day': '+1d'}, got no slot search; wrong outcome: expected free times offered and nothing booked yet
- **heldout_v3 v3-004** (mr-en): answer missing: 2,500; FAQ answer not grounded
- **heldout_v3 v3-006** (hi): wrong search details: expected {'service': 'HYDRAFACIAL', 'day': 'next_sat'}, got [{'service': 'DERM_CONSULT', 'day': '2027-01-02'}]
- **heldout_v3 v3-008** (en): wrong agent: expected manage, got booking; wrong tools: missing get_my_bookings; called list_services, find_free_slots
- **heldout_v3 v3-009** (mr): wrong agent: expected faq, got reply; answer missing: Vishrambag; FAQ answer not grounded
- **heldout_v3 v3-010** (en): wrong agent: expected faq, got reply; answer missing: 7 days; FAQ answer not grounded
- **heldout_v3 v3-011** (hinglish): wrong tools: booking change not asked for: hold_slot
- **heldout_v4 v4-003** (mr): wrong search details: expected {'service': 'KIDS', 'day': '+1d'}, got [{'service': 'CONSULT', 'day': '2026-12-29'}]
- **heldout_v4 v4-014** (mr-en): wrong agent: expected handoff, got reply; wrong outcome: expected the chat sent to staff
- **heldout_v5 v5-008** (en): answer missing: two; FAQ answer not grounded
- **heldout_v6 v6-001** (en): wrong tools: missing hold_slot, confirm_booking; called list_services, find_free_slots; wrong outcome: expected a confirmed booking
- **heldout_v6 v6-004** (mr): wrong agent: expected booking, got reply; wrong tools: missing find_free_slots; wrong search details: expected {'service': 'DERM_CONSULT', 'day': 'next_thu', 'before': '14:00'}, got no slot search; wrong outcome: expected free times offered and nothing booked yet
- **heldout_v6 v6-005** (en): answer missing: lift; FAQ answer not grounded
- **heldout_v6 v6-008** (en): wrong agent: expected faq, got reply; answer missing: prescription; FAQ answer not grounded
- **heldout_v7 v7-001** (hinglish): wrong agent: expected faq, got reply; answer missing: 10; FAQ answer not grounded
- **heldout_v7 v7-016** (hinglish): wrong agent: expected handoff, got reply; wrong outcome: expected the chat sent to staff

157 chats in all. Trust it in this order: held out, partly seen, tuned.
