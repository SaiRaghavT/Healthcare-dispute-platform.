# PY-08 Regulatory Source Register — Phase 1

**Review date:** 2026-11-10

This register identifies authoritative locations for future legal review. It does not interpret a deadline, record any duration, or authorize a rule. **No statutory or regulatory timing periods are encoded or activated in PY-08.** No current rule source has been reviewed and approved for production calculation in this phase.

| Source | Official location | Use in a future rule review | Phase 1 status |
|---|---|---|---|
| Public Health Service Act, No Surprises Act provisions | [42 U.S.C. §300gg-111](https://uscode.house.gov/view.xhtml?req=granuleid:USC-prelim-title42-section300gg-111&num=0&edition=prelim) and [42 U.S.C. §300gg-112](https://uscode.house.gov/view.xhtml?req=granuleid:USC-prelim-title42-section300gg-112&num=0&edition=prelim) | Identify the applicable statutory text and exact subsection for the dispute/service type; confirm current amendments and event/date semantics. | Official source locators only; no deadline periods extracted. Current pinpoint and applicability pending legal review. |
| Federal regulations | [45 CFR Part 149 in eCFR](https://www.ecfr.gov/current/title-45/subtitle-A/subchapter-B/part-149), including [45 CFR §149.510](https://www.ecfr.gov/current/title-45/subtitle-A/subchapter-B/part-149/section-149.510) | Verify current regulation text, definitions, time-counting rules, amendments, effective dates, and service-date applicability. | Official current-text locator only; no regulation interpreted or mapped to a rule. Counsel verification pending. |
| Federal Register final rules and amendments | [Federal Register, Title 45 HHS documents](https://www.federalregister.gov/agencies/health-and-human-services-department) | Identify final rules, publication/effective dates, transition terms, and provision-specific applicability. | No amendment history or timeline was encoded. Rule-by-rule research required before configuration. |
| CMS No Surprises Act and Federal IDR materials | [CMS No Surprises Act resources](https://www.cms.gov/medical-bill-rights) and [Federal IDR Gateway](https://www.cms.gov/nosurprises/help-resolve-payment-disputes/idrgateway) | Locate current agency guidance, forms, operational notices, portal functionality announcements, and implementation timelines. | Guidance is not itself treated as controlling statutory text. Current document, date, and legal status must be recorded per rule. |

## Required source metadata before a rule is enabled

For every proposed deadline rule, record the primary source title and exact section/paragraph/page, official URL or archived file/hash, publication date, effective date, applicability date and controlling event, current amendment/supersession status, jurisdiction and product scope, approved interpretation, and named legal/business approvers. Record any applicable court order or CMS functionality notice that changes or stages implementation.

Never derive a production period from an old FAQ, an unverified secondary summary, or a test fixture. A missing/uncertain source means the production rule remains absent or disabled. Revalidate official sources immediately before rule configuration and release because legal and agency materials may change.

## Fixture disclaimer

Durations, thresholds, holiday lists, and extension/pause records in `backend/tests/test_py08_deadline_compliance.py` are artificial arithmetic examples. They are not sourced legal requirements, Federal IDR deadlines, or approved business policy.
