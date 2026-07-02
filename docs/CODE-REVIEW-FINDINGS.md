# Code Review — Findings Report

_Executed per [docs/CODE-REVIEW-PLAN.md](CODE-REVIEW-PLAN.md). Multi-agent review: 27 review units across 7 phases, every finding adversarially verified against the source before inclusion._

**Verified findings:** 72  —  🔴 Critical: 7  |  🟠 Moderate: 27  |  🟡 Minor: 38

**By phase:** P1 Models: 8  |  P2 Data Access: 14  |  P3 Services: 12  |  P4 Commands: 14  |  P5 Vendors & Auth: 11  |  P6 Migrations: 1  |  P7 Tests: 12

> `verdict` = CONFIRMED (all verifiers agreed) or PLAUSIBLE (split vote). `votes` = confirming/total adversarial verifiers.

---

# Executive Summary

## Overall Assessment

The system is architecturally sound — clean CQRS separation, repository pattern, and Pydantic validation are applied consistently — but it carries a cluster of correctness defects that break stated functional requirements on valid inputs. The most damaging pattern is that the **domain models and read/write paths silently corrupt or reject legitimate numerical results**: adjusted prices are faked from raw closes (n6, n7), estimation ignores date overlap (n5), shorting/leverage runs crash at persistence (n1, n8, n9), and drawdown/turnover statistics are computed incorrectly (n4). None of the 7 criticals are cosmetic — each either crashes a supported functional path or produces materially wrong analytics that flow downstream into μ/Σ/optimization/backtest output. The test suite, while broad in count, is heavily mock-oracle based and does not exercise the SQL, upsert, or error paths it purports to cover, so many of these defects could regress undetected.

## Severity Totals

| Severity | Count |
|---|---|
| Critical | 7 |
| Moderate | 27 |
| Minor | 38 |
| **Total** | **72** |

## Systemic / Cross-Cutting Themes

**T1 — Adjusted-price fabrication corrupts the entire analytics pipeline (n6, n7).** The vendor schema has no `adj_close` field and adapters alias raw Schwab `close` into the adjusted-close column. Because every return, μ, Σ, covariance, optimization, and backtest reads `adj_close`, any split/dividend produces spurious returns system-wide. This is the highest-leverage single root cause.

**T2 — Long-only assumptions baked into value objects break FR10 shorting/leverage (n1, n8, n9, n39).** Weight bounds `[0,1]`, per-asset bounds `[0,1]`, and HHI/effective_n bounds all assume non-negative weights summing to 1. The solver already emits negative/leveraged weights, so a successful short/leveraged run crashes at model construction. A documented feature is unreachable.

**T3 — Non-deterministic / provenance-blind reads (n3, n13, n45, n46, n2).** Multiple read paths omit a disambiguating key or sort: `get_prices` ignores `vendor_id` (n3, corrupts returns), `get_latest` snapshot ignores `created_at` tiebreak (n13), risk-free lookups ignore `source` (n45), screening scores return in arbitrary order (n46), and `list()` lazy-loads an unloaded async relationship and crashes (n2). Recurring cause: natural/composite keys not fully honored on read.

**T4 — Missing-data / NaN handling is unsafe (n5, n15, n49, n60, n32, n18).** Estimation leaves partial NaNs that crash Ledoit-Wolf and mismatch μ windows (n5); drift growth silently treats missing assets as flat=1.0 (n15) or fabricates zero-drift on a wiped-out portfolio (n49); FRED (n60) and Schwab quote (n32) parsing crash on unexpected shapes; screening KeyErrors on missing metadata (n18). No consistent policy for absent/malformed observations.

**T5 — Wire contract drift from API-CONTRACT (n19, n22, n25, n27, n54, n56).** Command models bound directly as request bodies deviate from the published contract in field names, types, required-ness, and defaults (`rf_annual` required, `transaction_cost_bps` default 0 vs 10, `tickers` vs `asset_ids`, nested vs flat screening params, `benchmark_ticker` vs `benchmark_asset_id`, required `sub_class`). Contract-conformant clients silently lose parameters or get rejected.

**T6 — Vendor reliability requirements (FR3/NFR) unmet (n30, n31, n33, n32, n23).** No retry/backoff/rate-limit handling in either adapter (n30, n33), per-request httpx clients never closed (n31), batch quotes crash on partial shapes (n32), and ingest is not incremental (n23). The mandated "resilient to rate limits with exponential backoff" behavior is absent.

**T7 — Transaction-ownership and reproducibility gaps (n10, n12, n42, n24).** `get_session` owns the transaction while repositories also call `commit()` (n10), breaking the unit-of-work; `rf` is dropped on backtest persist and defaults to 0.0 on read (n12), violating FR16 exact reproducibility; solver exceptions never persist an ERROR run (n24); create() returns client-side entities without refresh (n42).

**T8 — Tests assert mocks/tautologies, not behavior (n34, n62, n63, n64, n65, n66, n67, n69, n70, n71, n72).** The persistence suite asserts against its own injected mocks and never exercises real SQL, upsert, composite-PK, or correlation math (n34, n69, n70); a dead `uid != uid` mock makes the reference-universe path unreachable (n63); vendor tests cover only the happy path (n71, n72); enum completeness and tolerance boundaries are unasserted (n66, n67). A broken WHERE/ORDER BY/upsert/retry would pass green.

**T9 — Index ordering deviates from spec DESC (n40, n61).** ORM and migration create ASC indexes where DB-SCHEMA specifies `bar_date DESC`/`obs_date DESC` — benign for performance but real doc/schema drift.

## Top Priority Fixes

1. **n6 / n7 — Add and populate `adj_close`.** Every downstream number is wrong across any split/dividend; this is the root of the largest correctness blast radius.
2. **n5 — Enforce common date overlap before estimation.** Partial NaNs crash Ledoit-Wolf (unhandled 500) and silently mismatch μ/Σ windows on very common inputs.
3. **n1 / n8 / n9 — Relax long-only weight/HHI bounds.** A successful FR10 short/leverage run currently crashes at persistence, losing solver output.
4. **n3 — Filter `get_prices` by `vendor_id`.** Duplicate same-date bars non-deterministically corrupt every return computation.
5. **n2 — Fix async lazy-load in `list()`.** Every `list()` call crashes once any run exists (MissingGreenlet).
6. **n4 — Include V₀=1 in max-drawdown.** A required FR15 output is understated and inconsistent with the per-point series.
7. **n10 — Resolve transaction ownership.** Mixed `session.begin()` + repository `commit()` breaks the OAuth write path and the unit-of-work guarantee.
8. **n28 / n29 — OAuth state validation + token encryption at rest.** CSRF state is generated but never checked (n28) and brokerage refresh tokens are stored in plaintext (n29) — direct security-spec violations.

## Notable Strengths

- **P6 Migrations** surfaced only one minor finding (n61), and it is a documented ASC/DESC index cosmetic — the migration otherwise faithfully mirrors the ORM and schema.
- The **upsert-on-conflict pattern is correctly established** in `prices.py`, `returns.py`, and `risk_free.py`; the defects (n14) are cases of an existing good pattern *not being followed*, not an absent one.
- **Covariance upper-triangle canonicalization** (i ≤ j by UUID) is implemented correctly in the domain model — the related findings (n65, n69) are test-coverage gaps, not logic errors.
- **Explainability scaffolding** exists and mostly uses concrete numbers per FR13/FR14; the drift issues (n16, n49) are verb/edge-case bugs on an otherwise spec-aligned template.
- The domain layer's **enum-constrained classification** (no free-text asset_class/geography) is correctly modeled, with only test-side assertions missing (n64, n66).

---

## Findings Index

| # | Sev | Phase | Location | Title |
|---|-----|-------|----------|-------|
| 1 | 🔴 critical | P1 Models | `src/domain/models/optimization.py:99` | PortfolioWeight.weight bound [0,1] makes short/leveraged results unstorable — crashes shorting runs |
| 2 | 🔴 critical | P2 Data Access | `src/infrastructure/persistence/repositories/optimization.py:116` | list() triggers async lazy-load of unloaded weights relationship, raising an error |
| 3 | 🔴 critical | P2 Data Access | `src/infrastructure/persistence/repositories/prices.py:42` | get_prices ignores vendor_id, returning duplicate same-date bars that corrupt return computation |
| 4 | 🔴 critical | P3 Services | `src/domain/services/backtest.py:430` | Summary max-drawdown omits the initial wealth V_0 = 1, understating MDD and contradicting the per-point drawdowns |
| 5 | 🔴 critical | P4 Commands | `src/commands/estimation.py:217` | Assumption estimation does not use common date overlap; partial NaNs corrupt μ/Σ and crash Ledoit-Wolf |
| 6 | 🔴 critical | P5 Vendors & Auth | `src/infrastructure/vendors/schemas.py:20` | VendorPriceBar has no adjusted-close field; adapters cannot surface adjusted prices as FR3/SYSTEM-SPEC mandate |
| 7 | 🔴 critical | P5 Vendors & Auth | `src/infrastructure/vendors/schwab.py:42` | Schwab candle 'close' is treated as adjusted close, corrupting all downstream returns |
| 8 | 🟠 moderate | P1 Models | `src/domain/models/optimization.py:30` | AssetBound min/max weight hard-capped to [0,1] — cannot express short/leveraged per-asset bounds |
| 9 | 🟠 moderate | P1 Models | `src/domain/models/optimization.py:124` | OptimizationResult.hhi/effective_n bounds assume long-only weights; leveraged/short results crash |
| 10 | 🟠 moderate | P2 Data Access | `src/infrastructure/database.py:31` | get_session unconditionally owns the transaction, conflicting with repositories that call session.commit() |
| 11 | 🟠 moderate | P2 Data Access | `src/infrastructure/persistence/repositories/__init__.py:43` | get_repositories()/Repositories aggregate is dead code that is out of sync with the actual repository set and wiring |
| 12 | 🟠 moderate | P2 Data Access | `src/infrastructure/persistence/repositories/backtest.py:110` | BacktestConfig.rf is dropped on persist and defaulted to 0.0 on read, breaking exact reproducibility (FR16) |
| 13 | 🟠 moderate | P2 Data Access | `src/infrastructure/persistence/repositories/holdings.py:56` | get_latest is non-deterministic when multiple snapshots share the same snapshot_date |
| 14 | 🟠 moderate | P2 Data Access | `src/infrastructure/persistence/repositories/universes.py:89` | add_assets does plain INSERT with no upsert, breaking asset promotion and benchmark re-flagging |
| 15 | 🟠 moderate | P3 Services | `src/domain/services/drift.py:183` | Missing prices are silently skipped in the growth product; a fully-missing asset is treated as flat (growth = 1.0) |
| 16 | 🟠 moderate | P3 Services | `src/domain/services/drift.py:249` | Alert verb chosen from price growth contradicts the weight change shown, producing self-contradictory explanations |
| 17 | 🟠 moderate | P3 Services | `src/domain/services/optimization.py:438` | Non-smooth abs()-based constraints violate SLSQP smoothness assumption for short-allowed portfolios |
| 18 | 🟠 moderate | P3 Services | `src/domain/services/screening.py:184` | Candidate present in covariance but missing Asset metadata crashes with KeyError |
| 19 | 🟠 moderate | P4 Commands | `src/commands/estimation.py:164` | rf_annual is required and non-nullable, contradicting API-CONTRACT 'override, uses latest from FRED if null' |
| 20 | 🟠 moderate | P4 Commands | `src/commands/holdings.py:64` | Mixed weight/market_value positions crash the handler (per-position validator allows heterogeneous modes) |
| 21 | 🟠 moderate | P4 Commands | `src/commands/holdings.py:76` | Duplicate tickers in a weight-based snapshot bypass dedup and can violate the (snapshot_id, asset_id) primary key |
| 22 | 🟠 moderate | P4 Commands | `src/commands/ingest.py:46` | IngestPrices request/response schema deviates from API-CONTRACT (tickers/vendor_name vs asset_ids/vendor; IngestResult fields) |
| 23 | 🟠 moderate | P4 Commands | `src/commands/ingest.py:95` | Price ingest is not incremental — always refetches full date range instead of only missing dates |
| 24 | 🟠 moderate | P4 Commands | `src/commands/optimization.py:113` | Solver exceptions are never mapped to a persisted ERROR run; audit trail is lost on unexpected failure |
| 25 | 🟠 moderate | P4 Commands | `src/commands/risk.py:151` | transaction_cost_bps default is 0.0 but API-CONTRACT specifies default 10 |
| 26 | 🟠 moderate | P4 Commands | `src/commands/risk.py:366` | Scenario stress testing (equity/rate/inflation shocks) is stubbed with 501, violating FR12 |
| 27 | 🟠 moderate | P4 Commands | `src/commands/screening.py:34` | RunScreeningCommand request shape deviates from API-CONTRACT; nominal_add_weight/score_weights silently ignored |
| 28 | 🟠 moderate | P5 Vendors & Auth | `src/infrastructure/auth/schwab_oauth.py:82` | OAuth state (CSRF) token is generated but never validated on callback |
| 29 | 🟠 moderate | P5 Vendors & Auth | `src/infrastructure/persistence/models/auth.py:24` | OAuth access & refresh tokens stored in plaintext in the database (NFR Security violation) |
| 30 | 🟠 moderate | P5 Vendors & Auth | `src/infrastructure/vendors/fred.py:47` | FRED adapter has no retries, backoff, or rate-limit handling required by FR3/NFR |
| 31 | 🟠 moderate | P5 Vendors & Auth | `src/infrastructure/vendors/schwab.py:64` | httpx.AsyncClient is created per-adapter and never closed; connections/sockets leak |
| 32 | 🟠 moderate | P5 Vendors & Auth | `src/infrastructure/vendors/schwab.py:99` | get_quotes crashes the whole batch on any error/partial quote shape and includes error entries as tickers |
| 33 | 🟠 moderate | P5 Vendors & Auth | `src/infrastructure/vendors/schwab.py:132` | No retry / exponential backoff; 429 rate-limit immediately aborts instead of retrying, violating NFR reliability |
| 34 | 🟠 moderate | P7 Tests | `tests/unit/infrastructure/persistence/repositories/test_assets.py:79` | No round-trip / real-SQL coverage: session interaction tests assert against the same mock they inject, not persisted values |
| 35 | 🟡 minor | P1 Models | `src/domain/models/enums.py:60` | cov_method enum omits nearest_psd value listed in DB-SCHEMA 3.5 |
| 36 | 🟡 minor | P1 Models | `src/domain/models/holdings.py:28` | market_value has no non-negativity constraint |
| 37 | 🟡 minor | P1 Models | `src/domain/models/holdings.py:40` | Snapshot label may be empty/whitespace |
| 38 | 🟡 minor | P1 Models | `src/domain/models/holdings.py:47` | Empty holdings snapshot bypasses the sum-to-1 weight invariant (FR2) |
| 39 | 🟡 minor | P1 Models | `src/domain/models/optimization.py:58` | leverage_cap allows values <1, which are infeasible under full investment |
| 40 | 🟡 minor | P2 Data Access | `src/infrastructure/persistence/models/market_data.py:25` | Indexes omit the DESC ordering mandated by DB-SCHEMA |
| 41 | 🟡 minor | P2 Data Access | `src/infrastructure/persistence/models/screening.py:64` | screening_runs defines a sector_gap_threshold column absent from DB-SCHEMA |
| 42 | 🟡 minor | P2 Data Access | `src/infrastructure/persistence/repositories/assumptions.py:116` | create() returns the client-side entity without flush/refresh, contradicting the documented DB-normalised return contract |
| 43 | 🟡 minor | P2 Data Access | `src/infrastructure/persistence/repositories/assumptions.py:175` | get_correlation_matrix silently drops entries and uses truthiness instead of None-check for sigma |
| 44 | 🟡 minor | P2 Data Access | `src/infrastructure/persistence/repositories/holdings.py:67` | list() eagerly loads positions via selectinload only to discard them |
| 45 | 🟡 minor | P2 Data Access | `src/infrastructure/persistence/repositories/risk_free.py:47` | get_rate_on and get_latest_rate ignore source, so lookups can cross data sources on a shared series_code |
| 46 | 🟡 minor | P2 Data Access | `src/infrastructure/persistence/repositories/screening.py:67` | get_by_id() returns candidate scores in arbitrary order, not rank order |
| 47 | 🟡 minor | P3 Services | `src/domain/services/backtest.py:333` | avg_turnover filters by turnover > 0.0 instead of by actual rebalance events, biasing the average |
| 48 | 🟡 minor | P3 Services | `src/domain/services/backtest.py:341` | Single-period backtest yields NaN annualized volatility (and Sharpe silently forced to 0) |
| 49 | 🟡 minor | P3 Services | `src/domain/services/drift.py:217` | Degenerate zero denominator returns target weights, masking a wiped-out portfolio as 'no drift / no rebalance' |
| 50 | 🟡 minor | P3 Services | `src/domain/services/estimation.py:104` | Docstring mislabels LedoitWolf as 'Oracle Approximating Shrinkage' (OAS) |
| 51 | 🟡 minor | P3 Services | `src/domain/services/optimization.py:341` | Long-only frontier feasibility only checks R* > max(mu); misses R* < min(mu) |
| 52 | 🟡 minor | P3 Services | `src/domain/services/optimization.py:347` | Per-asset bounds feasibility check omits the sum-of-maximums < 1 infeasibility case |
| 53 | 🟡 minor | P3 Services | `src/domain/services/screening.py:290` | Average pairwise correlation includes candidate's self-correlation when candidate is also in the reference |
| 54 | 🟡 minor | P4 Commands | `src/commands/assets.py:18` | sub_class made required though API-CONTRACT lists it as optional |
| 55 | 🟡 minor | P4 Commands | `src/commands/ingest.py:79` | IngestPrices does not validate start_date <= end_date (inconsistent with risk-free handler) |
| 56 | 🟡 minor | P4 Commands | `src/commands/risk.py:156` | RunBacktestCommand uses benchmark_ticker (str) while API-CONTRACT specifies benchmark_asset_id (UUID) |
| 57 | 🟡 minor | P4 Commands | `src/commands/screening.py:93` | Candidate pool universe type not validated (candidate_pool_id may point to an active universe) |
| 58 | 🟡 minor | P5 Vendors & Auth | `src/infrastructure/auth/schwab_oauth.py:104` | Concurrent refresh race can invalidate the rotated refresh token |
| 59 | 🟡 minor | P5 Vendors & Auth | `src/infrastructure/auth/schwab_oauth.py:166` | get_connection_status can crash on a tz-naive expires_at (inconsistent with _is_near_expiry) |
| 60 | 🟡 minor | P5 Vendors & Auth | `src/infrastructure/vendors/fred.py:63` | FRED response parsing crashes on missing 'value'/'date' keys instead of handling unexpected shapes |
| 61 | 🟡 minor | P6 Migrations | `alembic/versions/0001_initial_schema.py:570` | Time-series indexes created ASC where DB-SCHEMA specifies DESC on the date column |
| 62 | 🟡 minor | P7 Tests | `tests/unit/commands/test_optimization.py:266` | Turnover fallback test asserts only the lookup call, not that the constraint is actually ignored/applied |
| 63 | 🟡 minor | P7 Tests | `tests/unit/commands/test_screening.py:96` | Dead/incorrect reference-universe mock: `uid != uid` is always False, so ref_asset_ids branch is unreachable |
| 64 | 🟡 minor | P7 Tests | `tests/unit/domain/test_assets.py:53` | Several assertions are tautological ('is not None' / auto-generated ID) and do not verify a UUID or invalid-enum rejection |
| 65 | 🟡 minor | P7 Tests | `tests/unit/domain/test_assumptions.py:100` | from_full_matrix tests never exercise off-diagonal round-trip or unsorted asset_ids, so a broken upper-triangle build would still pass |
| 66 | 🟡 minor | P7 Tests | `tests/unit/domain/test_enums.py:37` | Enum completeness is not asserted; missing/extra members would go undetected |
| 67 | 🟡 minor | P7 Tests | `tests/unit/domain/test_holdings.py:50` | Sum-to-1 tolerance boundary and normalized-weight round-trip are untested; weak assertions let a broken validator pass |
| 68 | 🟡 minor | P7 Tests | `tests/unit/infrastructure/persistence/repositories/test_assumptions.py:10` | Unused import ReturnType and unused Frequency/date in fixture confuse intent |
| 69 | 🟡 minor | P7 Tests | `tests/unit/infrastructure/persistence/repositories/test_assumptions.py:58` | Covariance upper-triangle retrieval and correlation math are never exercised (only the None/missing path is tested) |
| 70 | 🟡 minor | P7 Tests | `tests/unit/infrastructure/persistence/repositories/test_prices.py:59` | bulk_insert upsert (on_conflict_do_update) path and rowcount are never tested |
| 71 | 🟡 minor | P7 Tests | `tests/unit/infrastructure/vendors/test_fred_adapter.py:34` | FredAdapter tests cover only the happy path — no error, rate-limit, or malformed-value simulation |
| 72 | 🟡 minor | P7 Tests | `tests/unit/infrastructure/vendors/test_schwab_adapter.py:138` | No test covers a second 401 after refresh — the path that raises raw HTTPStatusError instead of AuthenticationRequired |

---

## Detailed Findings

### P1 Models  (8 findings)

#### 1. 🔴 `CRITICAL` — PortfolioWeight.weight bound [0,1] makes short/leveraged results unstorable — crashes shorting runs

- **Location:** [src/domain/models/optimization.py:99](src/domain/models/optimization.py#L99)
- **Verdict:** CONFIRMED (2/2 verifiers)
- **Spec:** FR10 (Shorting allowed: wᵢ can be negative; Leverage cap Σ|wᵢ|≤L), DATA-MODEL 4.6
- **Issue:** weight is constrained to Field(ge=0.0, le=1.0). But FR10 mandates supporting shorting (wᵢ can be negative) and a leverage cap L>1 (Σ|wᵢ|≤L, so individual longs can exceed 1). The optimization service already produces such weights: src/domain/services/optimization.py:471 sets base_lower=-1.0 when constraints.long_only is False, and _clean_weights (line 567) preserves negative values. src/commands/optimization.py:212-219 then constructs PortfolioWeight(weight=float(solver_result.weights[i])) for every asset. A successful short-enabled or leveraged optimization therefore raises a Pydantic ValidationError at PortfolioWeight construction, aborting the run and losing the solver output. This breaks FR10 outright and causes a crash/data-loss on a valid functional path.
- **Fix:** Remove the ge=0.0/le=1.0 bounds on weight (leave it an unconstrained float), or make the allowed range conditional on the run's long_only flag. Weights that are negative (shorts) or >1 (leveraged longs) are legitimate and must be persistable.

#### 8. 🟠 `MODERATE` — AssetBound min/max weight hard-capped to [0,1] — cannot express short/leveraged per-asset bounds

- **Location:** [src/domain/models/optimization.py:30](src/domain/models/optimization.py#L30)
- **Verdict:** CONFIRMED (2/2 verifiers)  •  claimed: critical
- **Spec:** FR10 (Per-asset bounds wmin, wmax; Shorting allowed; Leverage cap), DATA-MODEL 4.6
- **Issue:** min_weight and max_weight are both Field(ge=0.0, le=1.0). FR10 requires per-asset bounds (wmin, wmax) that must be usable together with shorting (negative bounds) and leverage caps L>1 (bounds above 1). The solver applies these bounds directly: src/domain/services/optimization.py:489 does bounds[i] = (ab.min_weight, ab.max_weight). With the [0,1] clamp, a user can never specify e.g. min_weight=-0.2 for a permitted short leg or max_weight=1.5 for a leveraged leg — construction raises ValidationError. This silently makes the documented short/leverage feature unreachable via per-asset bounds, contradicting FR10.
- **Fix:** Drop the ge=0.0/le=1.0 constraints (keep only min_weight ≤ max_weight), or bound to a realistic short/leverage range (e.g. [-L, L]) rather than [0,1]. Long-only enforcement should come from the OptimizationConstraints.long_only flag / solver, not from a value-object clamp that blocks the short path.

#### 9. 🟠 `MODERATE` — OptimizationResult.hhi/effective_n bounds assume long-only weights; leveraged/short results crash

- **Location:** [src/domain/models/optimization.py:124](src/domain/models/optimization.py#L124)
- **Verdict:** CONFIRMED (2/2 verifiers)  •  claimed: critical
- **Spec:** FR10 (shorting/leverage), DATA-MODEL 4.7 (HHI=Σwᵢ², N_eff=1/HHI)
- **Issue:** hhi = Field(gt=0.0, le=1.0) and effective_n = Field(ge=1.0), with a validator (line 137) requiring effective_n == 1/hhi. HHI = Σwᵢ² is only ≤ 1 when weights are non-negative and sum to 1. Under shorting or leverage (which FR10 requires), Σwᵢ² can exceed 1 — e.g. weights [1.5, -0.5] give HHI=2.5 and effective_n=0.4. Both the le=1.0 bound on hhi and the ge=1.0 bound on effective_n then reject a mathematically valid result, raising ValidationError and aborting a successful short/leveraged run. The solver computes hhi/effective_n from the raw (possibly negative/leveraged) weights, so this is reachable.
- **Fix:** Relax the upper bound on hhi (keep gt=0.0 only) and the lower bound on effective_n (allow <1) so leveraged/short portfolios are representable, or gate these bounds on long_only. Keep the effective_n==1/hhi consistency validator.

#### 35. 🟡 `MINOR` — cov_method enum omits nearest_psd value listed in DB-SCHEMA 3.5

- **Location:** [src/domain/models/enums.py:60](src/domain/models/enums.py#L60)
- **Verdict:** PLAUSIBLE (1/2 verifiers)
- **Spec:** DB-SCHEMA 3.5 (cov_method: sample / ledoit_wolf / nearest_psd)
- **Issue:** DB-SCHEMA 3.5 documents the assumption_sets.cov_method column domain as 'sample / ledoit_wolf / nearest_psd'. The CovMethod enum only defines SAMPLE and LEDOIT_WOLF, with nearest-PSD split into a separate CovRepair enum and tracked via psd_repair_applied/psd_repair_note. The domain design (repair as a post-estimation flag, per CLAUDE.md) is defensible, but it diverges from the persisted column's stated value set, so a row written by another writer with cov_method='nearest_psd' would fail to parse into CovMethod. This is an enum/schema domain mismatch worth reconciling.
- **Fix:** Either update DB-SCHEMA 3.5 to drop nearest_psd from the cov_method domain (since repair is modeled separately) or add handling so a persisted 'nearest_psd' cov_method maps to the repair flag. Align the doc and the enum so the persisted domain and the model agree.

#### 36. 🟡 `MINOR` — market_value has no non-negativity constraint

- **Location:** [src/domain/models/holdings.py:28](src/domain/models/holdings.py#L28)
- **Verdict:** PLAUSIBLE (1/2 verifiers)
- **Spec:** DB-SCHEMA 3.2 (market_value = 'Optional dollar value'); FR2
- **Issue:** `market_value: float | None = None` accepts any float, including negatives, on a directly-constructed `HoldingsPosition`. A long-only holdings snapshot should not carry negative dollar values. While `from_market_values` indirectly rejects negative per-position values (because the resulting negative weight would fail the `weight: Field(ge=0.0)` bound), a position built directly via the constructor with a negative `market_value` and a valid weight is accepted, producing an internally inconsistent record (market_value < 0 but weight >= 0).
- **Fix:** Constrain the field, e.g. `market_value: float | None = Field(default=None, ge=0.0)`, so a persisted position's dollar value is never negative and stays consistent with the non-negative weight.

#### 37. 🟡 `MINOR` — Snapshot label may be empty/whitespace

- **Location:** [src/domain/models/holdings.py:40](src/domain/models/holdings.py#L40)
- **Verdict:** CONFIRMED (2/2 verifiers)
- **Spec:** DB-SCHEMA 3.2 (label = 'User-defined name')
- **Issue:** `label: str` has no length or non-blank constraint, so a snapshot can be created with `label=""`. DB-SCHEMA 3.2 describes label as a 'User-defined name' used to identify the snapshot in the UI and turnover/drift references; an empty label yields unidentifiable snapshots.
- **Fix:** Add a minimum-length / non-blank constraint, e.g. `label: str = Field(min_length=1)` and strip whitespace, to guarantee every snapshot is identifiable.

#### 38. 🟡 `MINOR` — Empty holdings snapshot bypasses the sum-to-1 weight invariant (FR2)

- **Location:** [src/domain/models/holdings.py:47](src/domain/models/holdings.py#L47)
- **Verdict:** PLAUSIBLE (1/2 verifiers)  •  claimed: moderate
- **Spec:** FR2 (REQUIREMENTS.md line 12); DB-SCHEMA 3.2 (weight 'must sum to 1 across snapshot')
- **Issue:** The `_weights_sum_to_one` validator short-circuits and returns `self` whenever `positions` is empty (`if not self.positions: return self`). Combined with `positions: list = Field(default_factory=list)` on the model, a `HoldingsSnapshot` can be constructed with zero positions and no error. Its weights sum to 0.0, not 1.0, yet the object is treated as a valid snapshot and can flow into screening as a reference portfolio (`reference_type = CURRENT_HOLDINGS`). Downstream screening math (DATA-MODEL 4.9: sigma_R = sqrt(w_R^T Sigma_R w_R), HHI_R = sum w_i^2, GapScore over represented classes) all operate over an empty reference and produce meaningless / degenerate scores or divide-by-zero on |R|. FR2 mandates the sum-to-1 invariant be enforced at the application layer before persistence, with no carve-out for empty portfolios.
- **Fix:** Require at least one position (e.g. treat an empty positions list as invalid, or validate `len(self.positions) >= 1` before the sum check). At minimum, do not silently accept an empty snapshot as satisfying the sum-to-1 rule; raise a ValueError so callers cannot persist a zero-weight reference portfolio.

#### 39. 🟡 `MINOR` — leverage_cap allows values <1, which are infeasible under full investment

- **Location:** [src/domain/models/optimization.py:58](src/domain/models/optimization.py#L58)
- **Verdict:** PLAUSIBLE (1/2 verifiers)  •  claimed: moderate
- **Spec:** DATA-MODEL 4.6 (Leverage cap Σ|wᵢ|≤L with Full investment Σw=1)
- **Issue:** leverage_cap is Field(default=None, gt=0.0), permitting values in (0,1). With the always-present full-investment constraint Σw=1 and Σ|wᵢ|≥|Σwᵢ|=1, any leverage_cap<1 makes the problem infeasible by construction (for long-only, Σ|wᵢ|=1 exactly, so L<1 is always infeasible). Accepting such a value at the model layer defers a guaranteed-infeasible run to the solver instead of rejecting a nonsensical configuration early. The review scope explicitly calls for leverage≥1.
- **Fix:** Constrain leverage_cap with ge=1.0 (L must be at least 1 to be feasible under full investment), rejecting sub-1 caps at validation time.

---

### P2 Data Access  (14 findings)

#### 2. 🔴 `CRITICAL` — list() triggers async lazy-load of unloaded weights relationship, raising an error

- **Location:** [src/infrastructure/persistence/repositories/optimization.py:116](src/infrastructure/persistence/repositories/optimization.py#L116)
- **Verdict:** CONFIRMED (2/2 verifiers)
- **Spec:** N/A (async SQLAlchemy correctness / crash)
- **Issue:** list() eager-loads only OrmOptRun.result (line 102: selectinload(OrmOptRun.result)) and deliberately omits weights for efficiency. But it then calls _run_to_domain(row) (line 116), which unconditionally iterates row.weights (line 56: weights = [_weight_to_domain(w) for w in row.weights]). The OrmOptRun.weights relationship has no lazy override, so it defaults to lazy='select'. On an AsyncSession, touching an unloaded lazy relationship outside a greenlet-spawn context raises sqlalchemy.exc.MissingGreenlet (or an implicit-IO/DetachedInstanceError). So every call to list() will crash the moment there is at least one matching run. The subsequent model_copy(update={'weights': []}) on line 119 never gets a chance to run because the exception fires while constructing `run` on line 116.
- **Fix:** Do not build the full domain object then blank the weights. Either add selectinload(OrmOptRun.weights) so the relationship is loaded, or (preferred for a header op) construct the header DomainOptRun without ever touching row.weights — e.g. add a `_run_to_domain_header(row)` that sets weights=[] directly, or pass an `include_weights: bool` flag to _run_to_domain that skips the `row.weights` access entirely.

#### 3. 🔴 `CRITICAL` — get_prices ignores vendor_id, returning duplicate same-date bars that corrupt return computation

- **Location:** [src/infrastructure/persistence/repositories/prices.py:42](src/infrastructure/persistence/repositories/prices.py#L42)
- **Verdict:** CONFIRMED (1/1 verifiers)
- **Spec:** DB-SCHEMA 3.3 (price_bars PK = asset_id, vendor_id, bar_date, frequency); FR3; DATA-MODEL 4.1
- **Issue:** The price_bars primary key is (asset_id, vendor_id, bar_date, frequency) per DB-SCHEMA 3.3, so the same asset/date/frequency may legitimately have multiple rows from different vendors (vendor provenance is an explicit FR3 goal, and vendor_name is a free, overridable parameter in commands/ingest.py — default 'schwab' but not fixed). get_prices filters only on asset_id and frequency (lines 44-47) and orders by bar_date.asc() with no vendor filter and no secondary sort key. When two vendors have bars for the same date, it returns BOTH rows with identical bar_date. Downstream, commands/estimation.py line 109 builds pd.Series({bar.bar_date: bar.adj_close for bar in bars}); the dict comprehension silently collapses duplicate dates, keeping whichever bar iterated last. Because ordering within a date is undefined, the adj_close used for that date — and therefore every simple/log return P_t/P_{t-1} spanning it (DATA-MODEL 4.1) — becomes non-deterministic and can mix prices from different vendors, producing wrong numerical returns feeding all estimation/optimization/risk output.
- **Fix:** Add a vendor_id parameter to get_prices (and get_latest_date) and filter OrmPriceBar.vendor_id == vendor_id so exactly one vendor's series is returned; alternatively pick a deterministic vendor per query (e.g. a configured primary) and add OrmPriceBar.vendor_id as a secondary order key. The read path must guarantee at most one bar per (asset_id, bar_date, frequency).

#### 10. 🟠 `MODERATE` — get_session unconditionally owns the transaction, conflicting with repositories that call session.commit()

- **Location:** [src/infrastructure/database.py:31](src/infrastructure/database.py#L31)
- **Verdict:** CONFIRMED (1/1 verifiers)  •  claimed: critical
- **Spec:** SYSTEM-SPEC 1.3-B (vendor auth/token persistence) and ENGINEERING-PRINCIPLES 'Minimize coupling'/'Make dependencies explicit' — single transaction owner per unit of work
- **Issue:** get_session yields the session from inside `async with session.begin()` (line 34), meaning the request-scoped generator OWNS the transaction and commits it exactly once on successful exit — a correct single unit-of-work only if nobody else commits on that session. However SqlTokenRepository (src/infrastructure/auth/token_repository.py:82 and :109) calls `self._session.commit()` on the very same session, and the command router wires that repository to the get_session-provided session (src/commands/router.py:224: `token_repository=SqlTokenRepository(session)`). In SQLAlchemy async, an inner `session.commit()` ends the transaction that `session.begin()` opened; when the get_session generator resumes and the `async with session.begin()` block runs its `__aexit__`, it attempts to commit an already-ended transaction. This raises (e.g. `InvalidRequestError`/'this session's transaction has been rolled back...' / 'the transaction is already committed') and, at minimum, breaks the atomic unit-of-work guarantee documented in src/commands/router.py:6-7. The Schwab OAuth callback path therefore errors or silently splits one logical write across two transactions. Root cause: get_session takes exclusive ownership of the transaction boundary while some repositories also assume ownership.
- **Fix:** Pick one transaction owner. Preferred: keep get_session as the sole owner (`async with AsyncSessionLocal() as session: async with session.begin(): yield session`) and remove all `session.commit()` calls from repositories (SqlTokenRepository), letting the outer boundary commit. Alternatively, make get_session commit-agnostic (yield the session WITHOUT `session.begin()`, and have each handler own its transaction), but then every write handler must commit. Do not mix the two models on the same session.

#### 11. 🟠 `MODERATE` — get_repositories()/Repositories aggregate is dead code that is out of sync with the actual repository set and wiring

- **Location:** [src/infrastructure/persistence/repositories/__init__.py:43](src/infrastructure/persistence/repositories/__init__.py#L43)
- **Verdict:** CONFIRMED (1/1 verifiers)
- **Spec:** ENGINEERING-PRINCIPLES: 'Minimize what you expose', 'Design for change', code smell 'Divergent Change / dead code'; SYSTEM-SPEC 1.3-B (risk-free & vendor data access)
- **Issue:** The Repositories dataclass and get_repositories() factory are presented (module + function docstrings, lines 1-53) as THE DI wiring seam for 'all repository instances bound to a single AsyncSession'. In reality nothing uses them: the command router (src/commands/router.py) constructs each SqlXxxRepository(session) directly per handler and never imports get_repositories. Worse, the aggregate is incomplete and therefore misleading: SqlRiskFreeRepository and SqlDataVendorRepository exist (src/infrastructure/persistence/repositories/risk_free.py, vendors.py) and ARE used by the router (router.py:78, :82), yet they are absent from the Repositories dataclass (lines 30-40) and from get_repositories (lines 54-66). Any developer who follows the documented pattern and switches to get_repositories() would silently lose access to the risk-free and vendor repositories, and the factory advertises a false 'all repositories' guarantee. The docstring example (line 51) also calls `repos.assets.get_by_id(...)`, referencing the specialised method name while the base contract (base.py:29) names it get — reinforcing the inconsistency.
- **Fix:** Either delete Repositories/get_repositories if the per-handler wiring in router.py is the intended pattern, or adopt it as the single DI seam and make it authoritative: add risk_free: SqlRiskFreeRepository and vendors: SqlDataVendorRepository fields, populate them in get_repositories, and refactor router.py handlers to consume the aggregate so drift cannot recur. Fix the docstring example to match the actual public method names.

#### 12. 🟠 `MODERATE` — BacktestConfig.rf is dropped on persist and defaulted to 0.0 on read, breaking exact reproducibility (FR16)

- **Location:** [src/infrastructure/persistence/repositories/backtest.py:110](src/infrastructure/persistence/repositories/backtest.py#L110)
- **Verdict:** CONFIRMED (1/1 verifiers)
- **Spec:** REQUIREMENTS FR16 ('All inputs' / 'exactly reproduce any past run'); DATA-MODEL 4.4 (Sharpe uses r_f), 4.5 (tangency uses r_f)
- **Issue:** The domain model BacktestConfig carries an `rf` field (src/domain/models/backtest.py:41) documented as 'the annualized risk-free rate used for Sharpe and tangency optimization' — an input consumed by the solver on every rebalance. The repository's create() (lines 111-123) never writes `rf` to any column (the ORM BacktestRun has no rf column), and _run_to_domain() (lines 61-68) never sets it, so it is reconstructed with the Pydantic default of 0.0. Consequently a run persisted with, say, rf=0.03 round-trips back as rf=0.0. Any attempt to reproduce the backtest (recompute tangency weights, Sharpe, etc.) will use the wrong risk-free rate and produce different numerical results. FR16 mandates storing 'All inputs' and the 'Ability to exactly reproduce any past run'; this is a hard violation. Note the DB-SCHEMA 3.9 backtest_runs table also omits rf, so the gap is systemic, but the repository is where the lossy round-trip occurs.
- **Fix:** Add an `rf` column to backtest_runs (ORM BacktestRun + Alembic migration), write entity.config.rf in create(), and read it in _run_to_domain() so BacktestConfig(rf=row.rf, ...) reconstructs the persisted value. Until the column exists, the run cannot be reproduced exactly.

#### 13. 🟠 `MODERATE` — get_latest is non-deterministic when multiple snapshots share the same snapshot_date

- **Location:** [src/infrastructure/persistence/repositories/holdings.py:56](src/infrastructure/persistence/repositories/holdings.py#L56)
- **Verdict:** CONFIRMED (1/1 verifiers)
- **Spec:** DB-SCHEMA 3.2 (snapshot_date is DATE); DB-SCHEMA line 66; CLAUDE.md 'most-recent-snapshot-by-date'
- **Issue:** get_latest orders only by snapshot_date DESC and takes the first row. snapshot_date is a DATE (day granularity — models/holdings.py line 32, DB-SCHEMA 3.2), so two snapshots recorded on the same calendar day (e.g. two brokerage imports the same day) are a realistic case. With a single-column DESC sort and LIMIT 1, Postgres may return either same-date row arbitrarily. Since this method selects the reference snapshot for screening and turnover ('Screening uses the most recent snapshot by snapshot_date' — DB-SCHEMA line 66), the wrong (older) same-date snapshot can silently be used as the reference, producing incorrect screening/turnover baselines.
- **Fix:** Add created_at DESC as a secondary sort key: .order_by(OrmSnapshot.snapshot_date.desc(), OrmSnapshot.created_at.desc()) so ties on snapshot_date resolve to the most recently ingested snapshot deterministically.

#### 14. 🟠 `MODERATE` — add_assets does plain INSERT with no upsert, breaking asset promotion and benchmark re-flagging

- **Location:** [src/infrastructure/persistence/repositories/universes.py:89](src/infrastructure/persistence/repositories/universes.py#L89)
- **Verdict:** CONFIRMED (1/1 verifiers)  •  claimed: critical
- **Spec:** REQUIREMENTS.md line 8; SYSTEM-SPEC.md line 121; DB-SCHEMA 3.1 universe_assets (PK (universe_id, asset_id))
- **Issue:** add_assets() unconditionally constructs a new OrmUniverseAsset row for every asset_id and adds it to the session, then flushes at line 96. The universe_assets table has a composite primary key (universe_id, asset_id) (DB-SCHEMA 3.1 universe_assets: 'PK (universe_id, asset_id)', mirrored in models/reference.py lines 109-118). If any asset_id is already a member of the universe, the flush raises a duplicate-primary-key IntegrityError and the whole command transaction is rolled back by the router. This directly breaks two required flows: (1) FR 'Support promoting assets from a candidate pool into an active universe' (REQUIREMENTS.md line 8 / SYSTEM-SPEC.md line 121) — re-adding an asset that already exists in the target universe fails; and (2) toggling the benchmark flag by re-adding an asset with is_benchmark=True fails instead of updating. Every other repository in this codebase that inserts into a table with a natural/composite key uses on_conflict_do_update (prices.py:88, returns.py:70, risk_free.py:37), so the correct pattern is established but not followed here.
- **Fix:** Replace the plain add() loop with a Postgres upsert: use sqlalchemy.dialects.postgresql.insert(OrmUniverseAsset).values(...).on_conflict_do_update(index_elements=['universe_id','asset_id'], set_={'is_benchmark': is_benchmark}) (or on_conflict_do_nothing if benchmark toggling on re-add is not desired), matching the pattern in prices.py/returns.py/risk_free.py.

#### 40. 🟡 `MINOR` — Indexes omit the DESC ordering mandated by DB-SCHEMA

- **Location:** [src/infrastructure/persistence/models/market_data.py:25](src/infrastructure/persistence/models/market_data.py#L25)
- **Verdict:** CONFIRMED (2/2 verifiers)
- **Spec:** DB-SCHEMA 3.3, 3.4
- **Issue:** DB-SCHEMA 3.3 specifies the price_bars indexes as (asset_id, bar_date DESC) and (frequency, bar_date DESC), 3.4 specifies return_series index as (asset_id, bar_date DESC), and 3.3 specifies risk_free_series index as (obs_date DESC). All four Index(...) declarations here create plain ascending btree indexes with no descending ordering (lines 25, 26, 56, 74). The spec calls for DESC because the dominant access pattern is 'most recent bar/observation first' (e.g. latest snapshot, latest rf, latest price). A plain ascending index CAN be scanned backwards by Postgres, so this is not a correctness bug, but for multi-column ORDER BY that mixes directions (e.g. ORDER BY asset_id, bar_date DESC) the planner cannot use a pure forward index scan and may add a sort step, deviating from the spec's intended index shape.
- **Fix:** Use SQLAlchemy descending index columns, e.g. Index("ix_price_bars_asset_date", "asset_id", text("bar_date DESC")) or the desc()-wrapped column, for all four indexes (price_bars asset/date and freq/date, return_series asset/date, risk_free_series obs_date) so the physical index ordering matches the spec.

#### 41. 🟡 `MINOR` — screening_runs defines a sector_gap_threshold column absent from DB-SCHEMA

- **Location:** [src/infrastructure/persistence/models/screening.py:64](src/infrastructure/persistence/models/screening.py#L64)
- **Verdict:** CONFIRMED (2/2 verifiers)
- **Spec:** DB-SCHEMA 3.6
- **Issue:** The ScreeningRun ORM model declares sector_gap_threshold (double precision, default 0.02) at line 64, but the screening_runs table in DB-SCHEMA 3.6 and the ER-DIAGRAM screening_runs entity define no such column (they stop at nominal_add_weight, score_weights, created_at). The column is used across the domain/service/repository layers, so it appears to be an intentional feature, but the schema spec — the stated ground truth — was never updated to include it. This is a schema/spec mismatch: an Alembic migration generated from these models will contain a column that the DB-SCHEMA document does not describe, creating drift between documented schema and actual schema.
- **Fix:** Either add sector_gap_threshold to the screening_runs definition in DB-SCHEMA.MD and ER-DIAGRAM.md (documenting its type, default 0.02, and meaning), or remove it from the ORM model if it is not actually a schema-level attribute, so the ORM and the spec agree.

#### 42. 🟡 `MINOR` — create() returns the client-side entity without flush/refresh, contradicting the documented DB-normalised return contract

- **Location:** [src/infrastructure/persistence/repositories/assumptions.py:116](src/infrastructure/persistence/repositories/assumptions.py#L116)
- **Verdict:** PLAUSIBLE (1/2 verifiers)
- **Spec:** domain/repositories/assumptions.py create() docstring
- **Issue:** The domain interface docstring (src/domain/repositories/assumptions.py lines 55-57) and the ORM (estimation.py line 43-45, created_at has server_default=func.now()) state that create() should return an AssumptionSet reflecting DB-generated fields such as created_at 'normalised to UTC'. But create() adds the rows and immediately returns the passed-in `assumption_set` (line 116) without awaiting a flush/refresh, and the ORM row is populated with the client-supplied created_at (line 93), not the server default. So the returned object never reflects any DB-side value; the documented contract is not honored. The same pattern exists in the optimization repository create() (returns `entity` on line 164).
- **Fix:** Either flush and refresh (await session.flush(); await session.refresh(set_row)) and rebuild the domain object from set_row, or update the docstring to state that persistence is caller-transaction-scoped and no DB-generated fields are reflected. Do not leave the contract claiming UTC normalisation that never occurs.

#### 43. 🟡 `MINOR` — get_correlation_matrix silently drops entries and uses truthiness instead of None-check for sigma

- **Location:** [src/infrastructure/persistence/repositories/assumptions.py:175](src/infrastructure/persistence/repositories/assumptions.py#L175)
- **Verdict:** CONFIRMED (2/2 verifiers)  •  claimed: moderate
- **Spec:** DATA-MODEL (corr(i,j)=cov(i,j)/(σ_i·σ_j)); DB-SCHEMA 3.5
- **Issue:** The guard `if sig_i and sig_j:` (line 175) has two problems. (1) It uses truthiness rather than `is not None`: a legitimately stored sigma of 0.0 would be treated as missing and the entry dropped (the domain model forbids sigma<=0, but this repository reads raw DB floats and must not assume the invariant held historically). (2) When a sigma lookup returns None because an asset_stats row is missing for an asset present in the covariance entries, the correlation entry is silently omitted, producing a correlation matrix that is inconsistent with the covariance matrix (fewer entries, missing pairs/diagonal) with no error or signal. A caller reconstructing a dense correlation matrix would get gaps or a dimension mismatch versus the covariance/stats.
- **Fix:** Change the guard to `if sig_i is not None and sig_j is not None:` and treat a missing sigma for an asset that appears in the covariance entries as a hard error (raise) rather than silently skipping, since it indicates corrupt/incomplete data. This keeps the returned correlation matrix 1:1 with the covariance matrix.

#### 44. 🟡 `MINOR` — list() eagerly loads positions via selectinload only to discard them

- **Location:** [src/infrastructure/persistence/repositories/holdings.py:67](src/infrastructure/persistence/repositories/holdings.py#L67)
- **Verdict:** CONFIRMED (1/1 verifiers)
- **Spec:** N/A (efficiency / self-inconsistency with stated intent)
- **Issue:** list() adds .options(selectinload(OrmSnapshot.positions)) (line 72) but then calls _snapshot_to_domain(row, include_positions=False) (line 78), which never reads row.positions. The selectinload still fires a second SQL query to fetch all positions for every returned snapshot, wasting a full round-trip and materializing potentially large position sets that are immediately thrown away. The inline comment even states the method returns 'header snapshots without positions for efficiency', contradicting the eager load.
- **Fix:** Remove the .options(selectinload(OrmSnapshot.positions)) from the list() statement since positions are intentionally excluded from the returned headers.

#### 45. 🟡 `MINOR` — get_rate_on and get_latest_rate ignore source, so lookups can cross data sources on a shared series_code

- **Location:** [src/infrastructure/persistence/repositories/risk_free.py:47](src/infrastructure/persistence/repositories/risk_free.py#L47)
- **Verdict:** CONFIRMED (1/1 verifiers)  •  claimed: moderate
- **Spec:** DB-SCHEMA 3.4 (unique key source, series_code, obs_date); DATA-MODEL 4.4/4.5 (r_f usage)
- **Issue:** The risk_free_series natural/unique key is (source, series_code, obs_date) per DB-SCHEMA 3.4 and the ORM UniqueConstraint (models/market_data.py line 75). bulk_upsert correctly writes source, but get_rate_on (lines 52-60) and get_latest_rate (lines 65-69) filter only on series_code and select ORDER BY obs_date DESC LIMIT 1. If the same series_code (e.g. 'DTB3') is ever ingested from more than one source, these queries return an arbitrary source's rate for a given obs_date (no source filter, no deterministic tiebreak), and the interface docstring in domain/repositories/risk_free.py (lines 13-14) even mis-states the key as (series_code, obs_date), omitting source. This yields a wrong risk-free rate feeding Sharpe/tangency (DATA-MODEL 4.4, 4.5).
- **Fix:** Add a source parameter (default 'FRED') to get_rate_on and get_latest_rate and include OrmRiskFree.source == source in the WHERE clause; fix the domain interface docstring to state the natural key as (source, series_code, obs_date).

#### 46. 🟡 `MINOR` — get_by_id() returns candidate scores in arbitrary order, not rank order

- **Location:** [src/infrastructure/persistence/repositories/screening.py:67](src/infrastructure/persistence/repositories/screening.py#L67)
- **Verdict:** CONFIRMED (1/1 verifiers)  •  claimed: moderate
- **Spec:** DB-SCHEMA 3.6 (rank: 1 = best candidate); DATA-MODEL 4.9 ('rank 1 = highest composite score')
- **Issue:** get_by_id() eager-loads scores via selectinload(OrmScreeningRun.scores) (line 67) and maps them in whatever order the relationship yields (line 74). The `scores` relationship (src/infrastructure/persistence/models/screening.py:87) declares no order_by, and the reconstructed domain ScreeningRun does not re-sort. Without an explicit ORDER BY, Postgres returns rows in an unspecified order, so the embedded `scores` list is not guaranteed to be rank-ordered (rank 1 first). Any UI/consumer that renders run.scores expecting 'best candidate first' (the sibling get_scores() explicitly promises rank-ordered results, and rank 1 = best per DB-SCHEMA 3.6) will display candidates in the wrong order.
- **Fix:** Either add order_by='ScreeningScore.rank' to the scores relationship, or sort the mapped scores by rank in get_by_id() before constructing the domain run (e.g. sorted(row.scores, key=lambda s: s.rank)).

---

### P3 Services  (12 findings)

#### 4. 🔴 `CRITICAL` — Summary max-drawdown omits the initial wealth V_0 = 1, understating MDD and contradicting the per-point drawdowns

- **Location:** [src/domain/services/backtest.py:430](src/domain/services/backtest.py#L430)
- **Verdict:** CONFIRMED (3/3 verifiers)
- **Spec:** DATA-MODEL 4.8 (V_0=1; DD_t = V_t/max_{u<=t}V_u - 1; MDD=min_t DD_t); FR15
- **Issue:** _compute_max_drawdown is called with `values` = the per-point `portfolio_value` array (line 332/351), which starts at V_1 = 1*(1+r_net_1) and NEVER includes the inception wealth V_0 = 1.0. `np.maximum.accumulate(values)` therefore uses V_1 (not V_0) as the running peak at the first observation. Consequently a first-period loss is invisible to the summary MDD: e.g. if r_net_1 = -0.10, values[0]=0.90, running_peak[0]=0.90, so DD_1 = 0.90/0.90 - 1 = 0.0, whereas DATA-MODEL §4.8 defines DD_t = V_t/max_{u<=t}V_u - 1 with V_0=1, giving the true DD_1 = 0.90/1 - 1 = -0.10. More generally, whenever the deepest trough is not preceded within the sample by a higher intra-sample peak (i.e., the drawdown builds from inception), the reported max_drawdown is too small in magnitude. This also makes the summary max_drawdown inconsistent with the per-point `drawdown` field, which IS computed correctly against peak_value initialized to 1.0 (lines 223-224). max_drawdown is a required FR15 output, so this yields a wrong numerical result.
- **Fix:** Prepend the inception wealth to the series before computing the running peak/drawdown, e.g. `series = np.concatenate(([1.0], values))` then compute drawdowns on `series` and drop the leading element (or keep it and align dates), or pass an explicit initial peak of 1.0 into np.maximum.accumulate. Ensure the summary MDD equals min of the per-point `drawdown` values, which already use peak_value=1.0.

#### 15. 🟠 `MODERATE` — Missing prices are silently skipped in the growth product; a fully-missing asset is treated as flat (growth = 1.0)

- **Location:** [src/domain/services/drift.py:183](src/domain/services/drift.py#L183)
- **Verdict:** PLAUSIBLE (1/2 verifiers)
- **Spec:** DATA-MODEL 4.11 (product over periods since last rebalance, lines 240-242); focus-area 'missing prices'
- **Issue:** `_compute_growth_factors` computes `(1.0 + window.pct_change().iloc[1:]).prod(axis=0)` (lines 182-183). `DataFrame.prod` defaults to `skipna=True`, so any NaN in an asset's price/return series is silently dropped from the product rather than flagged. Two failure modes: (1) an asset with a gap in the middle of the window has its growth computed over a non-contiguous subset of periods, distorting its implied weight relative to peers whose full series is used; (2) an asset that is entirely missing over the window (all NaN returns) yields an empty product, which pandas returns as 1.0 — so a delisted/absent asset is treated as perfectly flat (growth 1.0) and silently included in the normalization, corrupting every other asset's implied weight. The spec says the product runs over periods since last rebalance and this unit must handle 'missing prices'; neither case is detected.
- **Fix:** Detect missing data explicitly: check for NaNs in each asset's window before computing growth; drop such assets from `growth_factors` (so they are excluded from `common_ids` and normalization) and log/flag them, or require a fully-populated window. Do not rely on `skipna=True` swallowing gaps and do not let an empty product masquerade as growth = 1.0.

#### 16. 🟠 `MODERATE` — Alert verb chosen from price growth contradicts the weight change shown, producing self-contradictory explanations

- **Location:** [src/domain/services/drift.py:249](src/domain/services/drift.py#L249)
- **Verdict:** CONFIRMED (2/2 verifiers)
- **Spec:** FR13 / FR14 (REQUIREMENTS.md lines 100, 103-110); DATA-MODEL 4.11
- **Issue:** The explanation template picks the verb from the price growth factor: `if growth >= 1.0: movement = "grown"` else "fallen" (lines 249-252). But the sentence then reports the change in *weights*: `from {target*100}% to {current*100}%` (line 255). Weight direction and price direction can disagree: an asset whose price appreciated (growth > 1) can still see its portfolio weight FALL because peers appreciated more. In that breach case the alert reads e.g. "SPY has grown from 40.0% to 35.0% due to price appreciation since last rebalance" — the verb 'grown' directly contradicts the numbers 40%→35%. This violates the FR13/FR14 explainability requirement that alerts state concrete, accurate figures (the canonical example 'grown from 40% to 51%' has the verb tracking the WEIGHT change, not the price change).
- **Fix:** Choose the verb from the weight movement, not the price growth: `movement = "grown" if current >= target else "fallen"`. Keep the cause phrase driven separately by `growth` (price appreciation vs. decline), or reword to describe relative outperformance so the verb and the displayed percentages are always consistent.

#### 17. 🟠 `MODERATE` — Non-smooth abs()-based constraints violate SLSQP smoothness assumption for short-allowed portfolios

- **Location:** [src/domain/services/optimization.py:438](src/domain/services/optimization.py#L438)
- **Verdict:** PLAUSIBLE (2/3 verifiers)
- **Spec:** FR10 (leverage cap, concentration cap, turnover cap with shorting allowed)
- **Issue:** The leverage cap (line 435, cap - Sum|w|), concentration cap (line 441, c - |w[i]|), and turnover cap (line 449, T - Sum|w - w_prev|) are encoded with abs(), which is non-differentiable at w_i = 0 (or w_i = w_prev,i). SLSQP is a gradient-based method that finite-differences these constraints and assumes they are C1; near the kinks (exactly where these caps typically bind when shorting is allowed, FR10 'Shorting allowed') the gradient is discontinuous, which can cause SLSQP to stall, report failure, or converge to a point that does not actually respect the cap. For long-only runs abs() reduces to identity so it is fine, but the spec explicitly supports negative weights, and there these caps are numerically unreliable.
- **Fix:** For short-allowed problems, linearize the abs terms by introducing auxiliary variables/split constraints (e.g. add per-asset u_i >= w_i, u_i >= -w_i and constrain Sum u_i <= L / u_i <= c / Sum |w-w_prev| via splits), or solve these as a convex program (CVXPY) where |.| is handled exactly, instead of feeding non-smooth abs() to SLSQP.

#### 18. 🟠 `MODERATE` — Candidate present in covariance but missing Asset metadata crashes with KeyError

- **Location:** [src/domain/services/screening.py:184](src/domain/services/screening.py#L184)
- **Verdict:** PLAUSIBLE (2/3 verifiers)
- **Spec:** DATA-MODEL 4.9 (Signal 3 requires class/sector of candidate); robustness/NFR
- **Issue:** `score_candidates` builds `valid_ids` by filtering only on membership in `asset_index` (line 110: `[cid for cid in candidate_ids if cid in asset_index]`). It does NOT filter on membership in `candidate_assets`. `_compute_raw_signals` then dereferences `candidate_assets[cid]` at line 184 for the sector-gap signal. The calling command (src/commands/screening.py lines 110-118) constructs `candidate_assets` as `{aid: asset_map[aid] for aid in candidate_ids if aid in asset_map}` — i.e. it silently drops any candidate whose Asset row failed to load, while still passing the full `candidate_ids` list to the service. Thus a candidate that appears in the covariance matrix but whose metadata is absent survives the `valid_ids` filter and triggers an unhandled `KeyError` at line 184, aborting the entire screening run rather than skipping the one asset. This is a real crash path for a data-integrity gap the code otherwise tolerates elsewhere.
- **Fix:** Filter `valid_ids` on both indices AND metadata availability, e.g. `valid_ids = [cid for cid in candidate_ids if cid in asset_index and cid in candidate_assets]`, so candidates lacking metadata are skipped consistently with the way the command already drops them, rather than crashing the run.

#### 47. 🟡 `MINOR` — avg_turnover filters by turnover > 0.0 instead of by actual rebalance events, biasing the average

- **Location:** [src/domain/services/backtest.py:333](src/domain/services/backtest.py#L333)
- **Verdict:** CONFIRMED (3/3 verifiers)
- **Spec:** DATA-MODEL 4.10 (turnover); FR15 (turnover per period)
- **Issue:** rebal_turnovers is built by selecting points where `p.turnover > 0.0`. This is a proxy for 'rebalance dates' but is not equivalent: a genuine rebalance whose new optimizer weights happen to equal the current drifted weights (turnover exactly 0.0 — possible for EW_REBAL right after a rebalance with no drift, or an infeasible-fallback that returns prev_weights) is excluded from the denominator, inflating avg_turnover. Conversely non-rebalance periods always have turnover 0.0 and are correctly excluded, but the mean should be over the count of rebalance events, not the count of strictly-positive turnovers. The result is a subtly biased average turnover statistic.
- **Fix:** Track rebalance events explicitly (e.g., record is_rebalance on each point or count rebalances) and average turnover over rebalance events, so zero-turnover rebalances are included in the denominator. Alternatively average turnover over ALL periods if that is the intended semantics — but define it consistently.

#### 48. 🟡 `MINOR` — Single-period backtest yields NaN annualized volatility (and Sharpe silently forced to 0)

- **Location:** [src/domain/services/backtest.py:341](src/domain/services/backtest.py#L341)
- **Verdict:** CONFIRMED (3/3 verifiers)
- **Spec:** DATA-MODEL 4.2 (vol = sqrt(m)*s(r)); FR15
- **Issue:** When window_length == len(returns) - 1 the loop produces exactly one point, so T = 1. `np.std(net_returns, ddof=1)` on a length-1 array divides by (n-1)=0 and returns NaN, making annualized_vol NaN. sharpe then evaluates `NaN > 1e-12` -> False and is silently set to 0.0 (line 344-348), masking the degenerate NaN vol. The constructor only rejects window_length >= len(returns), so a one-period run is reachable and produces a NaN summary field plus a misleadingly clean 0.0 Sharpe.
- **Fix:** Require a minimum number of observations (e.g., raise ValueError when len(returns) - window_length < 2), or guard the volatility/Sharpe computation to return a well-defined value (e.g., 0.0 or None) when T < 2 rather than emitting NaN.

#### 49. 🟡 `MINOR` — Degenerate zero denominator returns target weights, masking a wiped-out portfolio as 'no drift / no rebalance'

- **Location:** [src/domain/services/drift.py:217](src/domain/services/drift.py#L217)
- **Verdict:** PLAUSIBLE (1/2 verifiers)  •  claimed: moderate
- **Spec:** DATA-MODEL 4.11 (implied-weight formula and portfolio rebalance trigger, lines 240-253)
- **Issue:** In `_compute_implied_weights`, when the normalization denominator `total <= 0.0` (every asset's weighted growth is zero/negative, e.g. all prices went to zero), the method returns `dict(target_weights)` unchanged (line 217). Back in `compute_drift`, `implied_weights[asset_id]` then equals `target` for every asset, so `drift_abs == 0`, no position breaches, and `any_breach` is False. The catastrophic scenario the spec's denominator guards against (implied weights undefined because Σ_j w_j*·growth_j = 0) is silently reported to the caller and DB as a perfectly on-target portfolio needing no rebalance, which is the opposite of the truth. This is the exact 'normalization denominator zero' edge case called out for this unit.
- **Fix:** Do not fabricate zero-drift output. Either raise a domain error / return a distinguished 'undefined drift' result the command handler can surface, or treat the wipeout explicitly (e.g. mark all positions breached with an explanation). Silently returning target weights must be removed because it inverts the breach signal.

#### 50. 🟡 `MINOR` — Docstring mislabels LedoitWolf as 'Oracle Approximating Shrinkage' (OAS)

- **Location:** [src/domain/services/estimation.py:104](src/domain/services/estimation.py#L104)
- **Verdict:** CONFIRMED (2/2 verifiers)
- **Spec:** REQUIREMENTS.md:35; SYSTEM-SPEC.md:60
- **Issue:** The LEDOIT_WOLF branch instantiates sklearn.covariance.LedoitWolf (line 122), which implements the Ledoit-Wolf shrinkage estimator. The docstring on line 104 describes it as 'Oracle Approximating Shrinkage via sklearn.covariance.LedoitWolf'. OAS is a distinct sklearn estimator (sklearn.covariance.OAS) with a different shrinkage-intensity formula. The label is simply wrong and could mislead a maintainer into thinking OAS shrinkage is being applied, or into swapping the estimator to 'fix' a perceived mismatch. The spec (REQUIREMENTS.md:35, SYSTEM-SPEC.md:60) calls for Ledoit-Wolf, which the code correctly uses — only the comment is wrong.
- **Fix:** Change the docstring wording to 'Ledoit-Wolf shrinkage via sklearn.covariance.LedoitWolf' to accurately describe the estimator in use.

#### 51. 🟡 `MINOR` — Long-only frontier feasibility only checks R* > max(mu); misses R* < min(mu)

- **Location:** [src/domain/services/optimization.py:341](src/domain/services/optimization.py#L341)
- **Verdict:** CONFIRMED (3/3 verifiers)  •  claimed: moderate
- **Spec:** DATA-MODEL 4.5 (mu_p in [min(mu_i), max(mu_i)]); FR11
- **Issue:** DATA-MODEL 4.5 states the long-only frontier target must satisfy mu_p in [min(mu_i), max(mu_i)]; if R* is outside this closed interval no long-only solution exists. check_feasibility only tests target_return > max_mu (lines 340-345) and never tests target_return < min(mu). optimize_frontier_point is public API and can be called directly (not only through compute_efficient_frontier, whose grid happens to start at mu_MVP). When R* < min(mu) under long-only the solver fails and the user gets the generic message 'No feasible solution at target return ... given the active constraints' (line 200) instead of the mandated plain-language reason with concrete numbers, and the necessary-infeasibility condition is not caught up front.
- **Fix:** In check_feasibility, when target_return is not None and constraints.long_only, also return INFEASIBLE when target_return < min(mu) - _WEIGHT_TOL, with a concrete plain-language reason (e.g. 'Target return X% is below the minimum achievable return Y% under long-only constraints').

#### 52. 🟡 `MINOR` — Per-asset bounds feasibility check omits the sum-of-maximums < 1 infeasibility case

- **Location:** [src/domain/services/optimization.py:347](src/domain/services/optimization.py#L347)
- **Verdict:** CONFIRMED (3/3 verifiers)
- **Spec:** DATA-MODEL 4.6 (full investment 1'w = 1, wmin<=w<=wmax); FR11
- **Issue:** check_feasibility rejects when the sum of per-asset min_weights exceeds 1.0 (lines 347-353), but it does not detect the symmetric necessary-infeasibility condition where the sum of per-asset max_weights on the bounded assets, plus the maximum achievable from unbounded assets, is below 1.0 (full-investment then impossible). In that case the solver merely fails and emits the generic 'Solver did not converge' / 'No feasible solution' message rather than a concrete plain-language reason.
- **Fix:** Add a complementary check: when asset_ids is available, if sum of max_weight over bounded assets + upper capacity of unbounded assets (1.0 or wmax) < 1.0 - tol, return INFEASIBLE with a numeric plain-language reason.

#### 53. 🟡 `MINOR` — Average pairwise correlation includes candidate's self-correlation when candidate is also in the reference

- **Location:** [src/domain/services/screening.py:290](src/domain/services/screening.py#L290)
- **Verdict:** CONFIRMED (3/3 verifiers)
- **Spec:** DATA-MODEL 4.9 Signal 1
- **Issue:** `_calc_avg_correlation` averages `corr_matrix[candidate_idx, reference_indices]`, where `reference_indices` (ctx.indices) is derived from every asset in `reference_weights`. If a candidate asset is itself a member of the reference portfolio (candidate pool overlapping current holdings), its own index is included in `reference_indices`, so the mean incorporates ρ_{c,c}=1.0. This inflates AvgCorr(c) toward 1 for exactly the candidates that overlap the reference, biasing them toward the least-favorable (most-correlated) end after inversion. The spec's Signal 1 sum is over r ∈ R and does not contemplate c ∈ R, so this is an ambiguous edge case, but the 1.0 self-term is clearly spurious as a diversification signal.
- **Fix:** Exclude the candidate's own index from the reference index set when computing the average (e.g. `[idx for idx in reference_indices if idx != candidate_idx]`), and return 0.0 if that leaves no reference assets, so an overlapping candidate is not penalized by its self-correlation of 1.0.

---

### P4 Commands  (14 findings)

#### 5. 🔴 `CRITICAL` — Assumption estimation does not use common date overlap; partial NaNs corrupt μ/Σ and crash Ledoit-Wolf

- **Location:** [src/commands/estimation.py:217](src/commands/estimation.py#L217)
- **Verdict:** CONFIRMED (1/1 verifiers)
- **Spec:** FR4 (Return Series Generation — common date overlap default); SYSTEM-SPEC 1.3C
- **Issue:** `_load_returns_df` builds `pd.DataFrame(data)` from per-asset {date: ret} dicts (line 309). When assets have non-identical observation dates (different trading calendars, listing gaps, missing data), pandas produces an OUTER join with NaN cells. The only cleanup is `returns_df.dropna(axis=1, how="all")` (line 217), which drops columns that are ENTIRELY empty but leaves partial NaNs in place. These partial NaNs then flow into estimation: (1) `compute_mu` HISTORICAL uses `returns.mean()` which silently skips NaNs, so different assets' μ are averaged over different, mismatched sample windows — a wrong numerical result; (2) `compute_sigma` SAMPLE uses `returns.cov()` (pairwise deletion) producing an inconsistent covariance across mismatched pairs; (3) `compute_sigma` LEDOIT_WOLF calls `LedoitWolf().fit(returns.to_numpy())`, and sklearn raises `ValueError: Input contains NaN`, crashing the request with an unhandled 500 for a very common input. FR4 mandates 'use common date overlap by default; document forward-fill behavior explicitly when used' and SYSTEM-SPEC 1.3C requires validated Σ estimation — neither is satisfied.
- **Fix:** After building the DataFrame, restrict to the common date overlap before estimation, e.g. `returns_df = returns_df.dropna(axis=0, how="any")` (drop any date where any active asset is missing a return), performed AFTER dropping fully-empty columns and re-checking the >=2 row / >=2 column guards. This yields a rectangular, NaN-free matrix so μ, Σ (both sample and Ledoit-Wolf) are computed over an identical window and Ledoit-Wolf no longer crashes.

#### 19. 🟠 `MODERATE` — rf_annual is required and non-nullable, contradicting API-CONTRACT 'override, uses latest from FRED if null'

- **Location:** [src/commands/estimation.py:164](src/commands/estimation.py#L164)
- **Verdict:** CONFIRMED (1/1 verifiers)
- **Spec:** API-CONTRACT (CreateAssumptionSetRequest.rf_annual nullable, FRED fallback)
- **Issue:** `CreateAssumptionSetCommand.rf_annual: float = Field(ge=0.0)` (line 164) has no default and is not Optional, so the field is REQUIRED on every request. API-CONTRACT `CreateAssumptionSetRequest` defines `rf_annual` as `nullable: true` and NOT in the required list, with description 'Override risk-free rate. If null, uses latest from FRED.' The implemented behavior forces every caller to supply rf_annual and provides no path to fall back to the latest FRED observation, breaking the documented contract and the intended integration between risk-free ingest (IngestRiskFree) and assumption creation.
- **Fix:** Make `rf_annual: float | None = Field(default=None, ge=0.0)`, and when None, look up the latest rf_annual for the lookback window from a RiskFreeRepository and use that; only error if no rate is available.

#### 20. 🟠 `MODERATE` — Mixed weight/market_value positions crash the handler (per-position validator allows heterogeneous modes)

- **Location:** [src/commands/holdings.py:64](src/commands/holdings.py#L64)
- **Verdict:** CONFIRMED (1/1 verifiers)  •  claimed: critical
- **Spec:** FR2 (Normalization: 'If market values are provided, the system normalizes to weights'); API-CONTRACT HoldingsPosition ('Provide weight OR market_value, not both')
- **Issue:** The command validator `HoldingsPositionInput._exactly_one_value` only enforces exactly-one-of weight/market_value PER position; nothing enforces that all positions use the SAME mode. The handler decides the mode from `command.positions[0].market_value is not None` (line 64). If the first position supplies market_value but a later one supplies weight, the market-value branch (lines 66-74) still builds `(asset_ids[...], p.market_value)` for every position; for the weight-only position `p.market_value` is None, so `HoldingsSnapshot.from_market_values` computes `sum(mv for _, mv in positions)` over a None and raises `TypeError` (unhandled 500). Symmetrically, if position[0] is weight-based but a later one is market_value-based, the weight branch (lines 77-84) passes `weight=None` into `HoldingsPosition(weight=...)` which has `ge=0.0` and is non-optional, raising a validation error. Either way a legitimately shaped request (each position valid on its own) produces a server crash instead of a clean 400.
- **Fix:** Add a `@model_validator(mode='after')` to `CreateHoldingsSnapshotCommand` that rejects mixed input: require that either every position has weight set or every position has market_value set, raising a ValueError (→ 400) otherwise. Then derive `uses_market_values` from that validated invariant.

#### 21. 🟠 `MODERATE` — Duplicate tickers in a weight-based snapshot bypass dedup and can violate the (snapshot_id, asset_id) primary key

- **Location:** [src/commands/holdings.py:76](src/commands/holdings.py#L76)
- **Verdict:** CONFIRMED (1/1 verifiers)
- **Spec:** DB-SCHEMA 3.2 current_holdings_positions PK = (snapshot_id, asset_id)
- **Issue:** `_resolve_tickers` dedups the ticker→asset_id map (lines 106-107), but the position lists are built by iterating over `command.positions` one-to-one (lines 70-73 and 77-84). If the caller supplies the same ticker twice, two HoldingsPosition rows are produced with the same asset_id. For the weight path their weights are summed independently against the sum-to-1 check, so e.g. VTI 0.5 + VTI 0.5 passes validation, then persistence hits the composite PK (snapshot_id, asset_id) (DB-SCHEMA 3.2 current_holdings_positions PK) and fails with an opaque IntegrityError/500 instead of a clean 400 — and semantically the duplicate double-counts the holding.
- **Fix:** Detect duplicate tickers up front (after upper-casing) in `CreateHoldingsSnapshotCommand` or the handler and reject with a 400, or aggregate duplicate positions deliberately; do not let two positions resolve to the same asset_id silently.

#### 22. 🟠 `MODERATE` — IngestPrices request/response schema deviates from API-CONTRACT (tickers/vendor_name vs asset_ids/vendor; IngestResult fields)

- **Location:** [src/commands/ingest.py:46](src/commands/ingest.py#L46)
- **Verdict:** CONFIRMED (1/1 verifiers)
- **Spec:** API-CONTRACT (IngestPricesRequest, IngestResult, ComputeReturnsResult schemas)
- **Issue:** The router binds `IngestPricesCommand` directly as the HTTP request body (router.py line 251), so this model IS the wire contract. API-CONTRACT `IngestPricesRequest` specifies `asset_ids: UUID[]` (required) and `vendor: enum[schwab]`, but the command exposes `tickers: list[str]` and `vendor_name: str` (lines 53, 57). Likewise `IngestResult` in the contract has `rows_inserted`, `rows_updated`, and `errors` as objects `{asset_id, error}`, whereas the code's `IngestResult` (lines 28-38) returns `vendor_name`, `items_requested`, `bars_inserted`, and `errors: list[str]`. Clients coded to the published contract will fail to call the endpoint or parse its response. (The same field-shape mismatch affects `ComputeReturnsResult` at estimation.py lines 51-57 vs the contract's `assets_processed`/`returns_computed`/`date_range`.)
- **Fix:** Reconcile the code and the contract: either update API-CONTRACT to match the ticker-based ingest and the actual result envelope, or rename/reshape the request/response models (asset_ids + vendor; rows_inserted/rows_updated; structured error objects) so the implemented endpoints honor the published schema.

#### 23. 🟠 `MODERATE` — Price ingest is not incremental — always refetches full date range instead of only missing dates

- **Location:** [src/commands/ingest.py:95](src/commands/ingest.py#L95)
- **Verdict:** CONFIRMED (1/1 verifiers)
- **Spec:** FR3 (incremental updates: only fetch missing dates); SYSTEM-SPEC 1.3B
- **Issue:** FR3 and SYSTEM-SPEC 1.3B require incremental updates: 'only fetch missing dates.' `IngestPricesHandler.handle` unconditionally calls `self._vendor.fetch_price_history(ticker, command.start_date, command.end_date, ...)` for the full requested window every time (lines 95-100), and never consults `PriceRepository.get_latest_date(asset_id, frequency)` (which exists precisely for this purpose, per prices.py line 36). Consequences: (1) wasted vendor API calls and quota consumption — directly at odds with the FR3/NFR reliability goal of resilience to rate limits; (2) re-downloading already-stored history on every ingest. While the final `bulk_insert` upsert prevents duplicate rows, the requirement to fetch only missing dates is violated.
- **Fix:** Before fetching, call `latest = await self._price_repo.get_latest_date(asset.asset_id, command.frequency)` and, when it is not None and >= command.start_date, set the effective fetch start to `latest + 1 day` (or `latest` if the vendor is exclusive of the boundary). Skip the vendor call entirely when `latest >= command.end_date`.

#### 24. 🟠 `MODERATE` — Solver exceptions are never mapped to a persisted ERROR run; audit trail is lost on unexpected failure

- **Location:** [src/commands/optimization.py:113](src/commands/optimization.py#L113)
- **Verdict:** CONFIRMED (1/1 verifiers)
- **Spec:** FR11 (REQUIREMENTS.md line 79) and FR16 (REQUIREMENTS.md lines 118-124); OptimizationStatus enum includes ERROR
- **Issue:** _call_solver (line 113) invokes the OptimizationService with no try/except, and the service only ever returns is_feasible True/False — it never yields an ERROR status. _build_optimization_run therefore only produces SUCCESS or INFEASIBLE. Any unexpected numerical failure (singular/ill-conditioned Σ, NaN, division in _build_result, etc.) propagates as an uncaught exception → HTTP 500 with NO OptimizationRun persisted. FR16 requires every run to store 'Solver status and infeasibility reason if applicable' with the ability to reproduce past runs, and FR11 explicitly covers the ERROR status ('When an optimization returns INFEASIBLE or ERROR ...'). ERROR is defined in OptimizationStatus but is unreachable here, so genuine solver errors leave no audit record.
- **Fix:** Wrap the _call_solver call in try/except; on unexpected exception, build and persist an OptimizationRun with status=ERROR and a plain-language infeasibility_reason capturing the failure, then return it (still 201 per the INFEASIBLE-style contract) instead of letting the exception escape unpersisted.

#### 25. 🟠 `MODERATE` — transaction_cost_bps default is 0.0 but API-CONTRACT specifies default 10

- **Location:** [src/commands/risk.py:151](src/commands/risk.py#L151)
- **Verdict:** CONFIRMED (1/1 verifiers)
- **Spec:** API-CONTRACT RunBacktestRequest, transaction_cost_bps default: 10 (lines 757-759)
- **Issue:** RunBacktestCommand (which is the HTTP request body per router.py:417) defines transaction_cost_bps with default=0.0. API-CONTRACT RunBacktestRequest (line 757-759) specifies default: 10. A client that omits transaction_cost_bps will silently get a zero-cost backtest, producing materially different (optimistically biased) net returns, turnover cost, and Sharpe than the contract promises. This is a direct wire-level contract deviation affecting numerical output.
- **Fix:** Change the default to 10.0 to match the contract (transaction_cost_bps: float = Field(default=10.0, ge=0.0)), or explicitly update the contract if a 0 default is intended. Note the service treats bps as bps, so ensure the 10 is interpreted as 10 bps, not 10 decimal.

#### 26. 🟠 `MODERATE` — Scenario stress testing (equity/rate/inflation shocks) is stubbed with 501, violating FR12

- **Location:** [src/commands/risk.py:366](src/commands/risk.py#L366)
- **Verdict:** CONFIRMED (1/1 verifiers)  •  claimed: critical
- **Spec:** FR12 (REQUIREMENTS.md line 94); SYSTEM-SPEC §F line 96; API-CONTRACT ApplyScenarioRequest/ScenarioResult
- **Issue:** ApplyScenarioHandler.handle unconditionally raises HTTPException(501), refusing to compute any scenario result. FR12 (REQUIREMENTS.md line 94) mandates the system "Compute and store ... Scenario stress results (equity shock, rate shock, inflation spike)", and SYSTEM-SPEC §F line 96 lists "Scenario shocks: equity -X%, rates +Y bps, inflation spike (simple factor shocks)" as an in-scope v1 Risk Analytics feature. The API-CONTRACT fully specifies POST /commands/scenarios/{id}/apply returning a ScenarioResult with shocked_return/shocked_vol. The handler's justification (that per-asset factor sensitivities are 'not part of the v1 data model' and are deferred to v1.1) contradicts the spec, which calls for SIMPLE factor shocks, not a full beta/duration factor model. A mandated functional requirement is therefore entirely unimplemented.
- **Fix:** Implement simple factor-shock stress in the risk domain service: apply the scenario shocks (e.g. equity return shock scaled by asset class/beta proxy, rate shock scaled by a duration proxy, inflation shock) to the run's weights to produce shocked_return (and shocked_vol where derivable), persist a ScenarioResult, and return it. If a lightweight sensitivity mapping is genuinely unavailable, at minimum apply the documented equity/rate/inflation shocks against asset-class buckets rather than returning 501.

#### 27. 🟠 `MODERATE` — RunScreeningCommand request shape deviates from API-CONTRACT; nominal_add_weight/score_weights silently ignored

- **Location:** [src/commands/screening.py:34](src/commands/screening.py#L34)
- **Verdict:** CONFIRMED (1/1 verifiers)
- **Spec:** API-CONTRACT RunScreeningRequest (docs/API-CONTRACT.md lines 463-499); FR6 default signal weights
- **Issue:** API-CONTRACT `RunScreeningRequest` (lines 463-499) defines the tuning parameters as TOP-LEVEL request fields: `nominal_add_weight` (default 0.05) and a `score_weights` object with `correlation/marginal_vol/sector_gap/hhi`. This command instead exposes a single nested `config: ScreeningConfig | None` field (line 34) whose shape is `{nominal_add_weight, sector_gap_threshold, score_weights:{...}}`. Because Pydantic ignores unknown fields by default, a contract-conformant client that POSTs `{..., "nominal_add_weight":0.03, "score_weights":{...}}` will have those fields silently dropped, `config` will default to None, and the handler (line 120) falls back to `ScreeningConfig.default()`. The caller's screening weights and nominal-add weight are silently lost, producing scores computed with defaults rather than the requested parameters — an FR6 reproducibility/contract violation with no error surfaced.
- **Fix:** Flatten the command to match the contract: expose `nominal_add_weight: float = 0.05` and `score_weights: ScoreWeights` (plus `sector_gap_threshold` if kept) as top-level fields, and assemble the internal `ScreeningConfig` inside the handler. Alternatively update the API-CONTRACT if the nested shape is intended, but the two must agree.

#### 54. 🟡 `MINOR` — sub_class made required though API-CONTRACT lists it as optional

- **Location:** [src/commands/assets.py:18](src/commands/assets.py#L18)
- **Verdict:** CONFIRMED (1/1 verifiers)  •  claimed: moderate
- **Spec:** API-CONTRACT CreateAssetRequest required list (docs/API-CONTRACT.md lines 159-161)
- **Issue:** API-CONTRACT `CreateAssetRequest` (lines 159-185) marks only `[ticker, name, asset_class, geography, currency]` as required; `sub_class` is a listed-but-optional property. Here `sub_class: str` (line 18) has no default, so Pydantic makes it mandatory. A contract-conformant request that omits `sub_class` (valid per the contract) is rejected with a 422 by this command. This is a request-schema deviation that will break otherwise-valid clients.
- **Fix:** Give `sub_class` a default (e.g. `sub_class: str = ""` or `str | None = None`, aligned with how the domain/DB treats it) so it is optional, matching the contract; or amend the contract to declare it required if that is the intent.

#### 55. 🟡 `MINOR` — IngestPrices does not validate start_date <= end_date (inconsistent with risk-free handler)

- **Location:** [src/commands/ingest.py:79](src/commands/ingest.py#L79)
- **Verdict:** CONFIRMED (1/1 verifiers)
- **Spec:** API-CONTRACT (VALIDATION_ERROR); consistency with IngestRiskFreeHandler
- **Issue:** `IngestPricesHandler.handle` performs no ordering check on `command.start_date`/`command.end_date`, whereas `IngestRiskFreeHandler.handle` explicitly rejects `start_date > end_date` with a 400 (lines 164-168). With an inverted range the vendor is queried for an empty/invalid window and each ticker silently records 'vendor returned no bars', masking the user's input error as a data-availability problem.
- **Fix:** Add the same guard at the top of IngestPricesHandler.handle: if command.start_date > command.end_date, raise HTTPException(status_code=400, detail='start_date must not be after end_date.'). Consider a Pydantic model_validator on both commands to centralize the check.

#### 56. 🟡 `MINOR` — RunBacktestCommand uses benchmark_ticker (str) while API-CONTRACT specifies benchmark_asset_id (UUID)

- **Location:** [src/commands/risk.py:156](src/commands/risk.py#L156)
- **Verdict:** CONFIRMED (1/1 verifiers)
- **Spec:** API-CONTRACT RunBacktestRequest benchmark_asset_id (lines 737-739)
- **Issue:** The wire request model RunBacktestCommand (router.py:417) exposes benchmark_ticker: str | None, but API-CONTRACT RunBacktestRequest (lines 737-739) defines benchmark_asset_id (UUID, nullable) and the BacktestRun response schema also references benchmark_asset_id. The handler does resolve the ticker to an asset_id for storage (line 300-316), so behavior is functionally reasonable, but the request field name/type deviates from the published contract, which will break contract-driven clients and generated SDKs. The command also introduces rf and frequency fields not present in RunBacktestRequest.
- **Fix:** Either accept benchmark_asset_id: UUID | None to match the contract (and drop the ticker lookup), or update API-CONTRACT to document benchmark_ticker plus the added rf/frequency fields so the contract and implementation agree.

#### 57. 🟡 `MINOR` — Candidate pool universe type not validated (candidate_pool_id may point to an active universe)

- **Location:** [src/commands/screening.py:93](src/commands/screening.py#L93)
- **Verdict:** CONFIRMED (1/1 verifiers)  •  claimed: moderate
- **Spec:** FR6 ('Accept a candidate pool'); FR1 (distinguish active universes from candidate pools); API-CONTRACT RunScreeningRequest candidate_pool_id description
- **Issue:** FR6 and API-CONTRACT require `candidate_pool_id` to reference a universe with `universe_type = candidate_pool` ('Universe with universe_type = candidate_pool'). The handler only calls `self._universe_repo.get_asset_ids(command.candidate_pool_id)` (line 93) and checks for emptiness; it never loads the universe to confirm its type. An active universe (or even a non-existent universe id that happens to have join rows) is accepted and scored, conflating optimization universes with screening pools. Likewise the reference universe branch (line 169) loads the universe but does not assert it is a seed/active universe. This is a missing spec-mandated validation that lets screening run against the wrong kind of universe.
- **Fix:** After resolving the candidate pool, fetch the Universe via `universe_repo.get_by_id` and raise 422/400 if `universe_type != UniverseType.CANDIDATE_POOL`; if empty/None raise 404. This enforces the active-vs-candidate_pool distinction the spec mandates.

---

### P5 Vendors & Auth  (11 findings)

#### 6. 🔴 `CRITICAL` — VendorPriceBar has no adjusted-close field; adapters cannot surface adjusted prices as FR3/SYSTEM-SPEC mandate

- **Location:** [src/infrastructure/vendors/schemas.py:20](src/infrastructure/vendors/schemas.py#L20)
- **Verdict:** CONFIRMED (1/1 verifiers)
- **Spec:** REQUIREMENTS.md FR3; SYSTEM-SPEC section B; DB-SCHEMA price_bars (adj_close vs close)
- **Issue:** FR3 (REQUIREMENTS.md 'FR3 — Market Data Ingest') and SYSTEM-SPEC section B both require the ingest layer to 'Pull adjusted close prices (and corporate action metadata if available)', and DB-SCHEMA price_bars models adj_close as the primary (non-null) return-basis column with an independent nullable unadjusted 'close'. VendorPriceBar exposes only 'close' (lines 29-37) and no adj_close/split/dividend metadata. Downstream (src/commands/ingest.py:105-113) is therefore forced to do adj_close=bar.close, close=bar.close — collapsing adjusted and unadjusted into the same value. All return computation reads adj_close (src/commands/estimation.py:110, risk.py:129/281/313), so across any split or dividend the returns, mu, sigma, and covariance are computed on UNADJUSTED prices, producing materially wrong numerical results (e.g. a 2:1 split shows a spurious -50% return). The comment 'Schwab returns split/dividend-adjusted prices in the close field' is false: Schwab /pricehistory candles carry raw OHLC 'close' only, with no adjusted field.
- **Fix:** Add an explicit adj_close field to VendorPriceBar (and optional corporate-action metadata such as split_ratio/dividend), require adapters to populate it, and have SchwabAdapter._parse_candle set adj_close from an actually-adjusted source (Schwab requires needExtendedHoursData / a corporate-actions call, or a distinct adjusted endpoint) rather than aliasing raw close. Update ingest.py to map bar.adj_close and bar.close separately.

#### 7. 🔴 `CRITICAL` — Schwab candle 'close' is treated as adjusted close, corrupting all downstream returns

- **Location:** [src/infrastructure/vendors/schwab.py:42](src/infrastructure/vendors/schwab.py#L42)
- **Verdict:** CONFIRMED (1/1 verifiers)
- **Spec:** REQUIREMENTS.md FR3 ('Pull adjusted close prices'); SYSTEM-SPEC section B
- **Issue:** _parse_candle maps candle['close'] straight into VendorPriceBar.close (line 51), which ingest.py then stores as adj_close. Schwab MarketData v1 /pricehistory returns raw, unadjusted OHLC candles; there is no adjusted-close field in the candle object. Because the entire estimation/risk pipeline computes returns from adj_close, every asset that experienced a split or dividend inside the requested window yields incorrect returns and hence incorrect mu/sigma/covariance and optimization output. This is a silent numerical-correctness defect, not a crash.
- **Fix:** Do not equate raw close with adjusted close. Fetch true adjusted prices (or corporate-action factors) from Schwab and set an adj_close distinct from close. If Schwab cannot provide adjustment, document the limitation and apply an adjustment step during ingest before persisting adj_close.

#### 28. 🟠 `MODERATE` — OAuth state (CSRF) token is generated but never validated on callback

- **Location:** [src/infrastructure/auth/schwab_oauth.py:82](src/infrastructure/auth/schwab_oauth.py#L82)
- **Verdict:** CONFIRMED (2/2 verifiers)  •  claimed: critical
- **Spec:** OAuth2 authorization-code CSRF protection (RFC 6749 sec 10.12)
- **Issue:** generate_state() (line 64) produces a CSRF state and get_authorization_url() (line 68) embeds it in the authorize request, but handle_callback(code) takes only the authorization code and never receives or compares the state returned by Schwab against the value stored in the user's session. A grep confirms generate_state/state are referenced nowhere outside this file, so the state is a dead-end with no verification. Without state validation the authorization-code flow is open to CSRF / login-CSRF: an attacker can trick the victim's browser into completing a callback with an attacker-controlled code, causing the victim's app to bind the attacker's Schwab tokens (or an attacker to replay a leaked callback). This defeats the sole purpose of the state parameter.
- **Fix:** Change handle_callback to accept the returned state and the expected/stored state, e.g. handle_callback(code, returned_state, expected_state), and reject (return False / raise) when secrets.compare_digest(returned_state, expected_state) is False before exchanging the code. Persist the expected state in server-side session state at get_authorization_url time.

#### 29. 🟠 `MODERATE` — OAuth access & refresh tokens stored in plaintext in the database (NFR Security violation)

- **Location:** [src/infrastructure/persistence/models/auth.py:24](src/infrastructure/persistence/models/auth.py#L24)
- **Verdict:** PLAUSIBLE (1/2 verifiers)  •  claimed: critical
- **Spec:** REQUIREMENTS.md NFR Security (line 145)
- **Issue:** The oauth_tokens table stores access_token and refresh_token as plain String columns, and SqlTokenRepository.save_tokens/get_tokens (token_repository.py lines 69-70, 95-96) write and read them verbatim with no encryption. REQUIREMENTS.md NFR Security (line 145) mandates: 'API keys stored in environment variables or secrets manager; never in code or DB.' A Schwab refresh token is a long-lived (7-day rolling) credential that grants full access to the user's brokerage account; storing it in cleartext means any DB read (backup, replica, dump, SQL-injection, or a DBA/least-privilege violation) exposes account-level credentials. This is a direct, hard spec violation and a real security hole.
- **Fix:** Encrypt access_token and refresh_token at rest before persisting: derive a key from an env/secrets-manager-provided master key (e.g. Fernet/AES-GCM via cryptography), encrypt in SqlTokenRepository.save_tokens and decrypt in get_tokens, or use pgcrypto. Never store the raw token. Store an authenticated-encryption ciphertext (and, ideally, use a dedicated least-privilege DB role for this table).

#### 30. 🟠 `MODERATE` — FRED adapter has no retries, backoff, or rate-limit handling required by FR3/NFR

- **Location:** [src/infrastructure/vendors/fred.py:47](src/infrastructure/vendors/fred.py#L47)
- **Verdict:** CONFIRMED (1/1 verifiers)
- **Spec:** REQUIREMENTS.md NFR Reliability; FR3 ('Handle rate limiting, retries, and vendor outage fallback gracefully')
- **Issue:** fetch_risk_free_series issues a single GET (line 47) then raise_for_status (line 57). There is no retry, no exponential backoff, no 429/Retry-After handling, and no logging on failure, even though the module imports and configures a logger (line 15) never used. FR3 and NFR Reliability require ingest to be resilient to rate limits and outages with backoff and logging; a single FRED hiccup aborts risk-free ingest with an unretried HTTPStatusError.
- **Fix:** Add a bounded retry-with-backoff loop covering 429 and 5xx/transient network errors, honor Retry-After, and log attempts/failures via the existing logger.

#### 31. 🟠 `MODERATE` — httpx.AsyncClient is created per-adapter and never closed; connections/sockets leak

- **Location:** [src/infrastructure/vendors/schwab.py:64](src/infrastructure/vendors/schwab.py#L64)
- **Verdict:** CONFIRMED (1/1 verifiers)
- **Spec:** REQUIREMENTS.md NFR Reliability; httpx async client lifecycle correctness
- **Issue:** __init__ instantiates self._client = httpx.AsyncClient() (line 64) but the adapter exposes no aclose()/__aenter__/__aexit__ and nothing calls _client.aclose(). The router constructs a fresh SchwabAdapter (and FredAdapter) per request (src/commands/router.py:227, 244), so every ingest/quote request leaks an unclosed connection pool. Under load this exhausts sockets/file descriptors and triggers 'Unclosed client' warnings; it also defeats connection reuse across requests. FRED (fred.py:32) has the identical leak.
- **Fix:** Inject a shared long-lived AsyncClient (with an explicit Timeout) into the adapters, or implement async context-manager support and close the client; do not create a new client per request without closing it.

#### 32. 🟠 `MODERATE` — get_quotes crashes the whole batch on any error/partial quote shape and includes error entries as tickers

- **Location:** [src/infrastructure/vendors/schwab.py:99](src/infrastructure/vendors/schwab.py#L99)
- **Verdict:** CONFIRMED (1/1 verifiers)
- **Spec:** src/infrastructure/vendors/base.py:32-36 (get_quotes contract: missing tickers omitted); FR3 parsing robustness
- **Issue:** get_quotes builds the result via quote['quote']['lastPrice'] over every key in the response (lines 99-102). Schwab /quotes returns per-symbol objects that are NOT uniform: error/invalid symbols come back with an 'invalidSymbols' list or an 'error' object lacking the nested 'quote'/'lastPrice' keys, and delayed/quote-type variants may key the price differently. A single such entry raises KeyError/TypeError and aborts quotes for ALL requested tickers, contradicting the base-class contract (base.py:35) that 'missing tickers are omitted'. It can also iterate non-symbol envelope keys.
- **Fix:** Iterate only real symbol entries, use .get() chains, skip entries lacking a numeric lastPrice (or fall back to a documented alternate price field), and omit rather than crash on missing/invalid symbols.

#### 33. 🟠 `MODERATE` — No retry / exponential backoff; 429 rate-limit immediately aborts instead of retrying, violating NFR reliability

- **Location:** [src/infrastructure/vendors/schwab.py:132](src/infrastructure/vendors/schwab.py#L132)
- **Verdict:** CONFIRMED (1/1 verifiers)
- **Spec:** REQUIREMENTS.md NFR Reliability ('exponential backoff and logging'); FR3; SYSTEM-SPEC section B ('rate limiting, retries, and vendor outage fallback')
- **Issue:** NFR Reliability (REQUIREMENTS.md) states 'Data ingest resilient to API rate limits with exponential backoff and logging', and FR3/SYSTEM-SPEC require handling 'rate limiting, retries, and vendor outage fallback gracefully'. _get performs at most one retry — and only for a 401 token refresh. On HTTP 429 it raises RateLimitError immediately (line 144-145) with no Retry-After honoring and no backoff, and on transient 5xx / connection errors raise_for_status (line 147) propagates on the first attempt with no retry. There is thus no exponential backoff and no vendor-outage fallback anywhere in the adapter, directly contradicting the mandated reliability behavior.
- **Fix:** Wrap the request in a bounded retry loop with exponential backoff + jitter for 429 and 5xx/connection errors, honor the Retry-After header on 429, log each retry, and only raise RateLimitError after retries are exhausted.

#### 58. 🟡 `MINOR` — Concurrent refresh race can invalidate the rotated refresh token

- **Location:** [src/infrastructure/auth/schwab_oauth.py:104](src/infrastructure/auth/schwab_oauth.py#L104)
- **Verdict:** PLAUSIBLE (1/2 verifiers)  •  claimed: moderate
- **Spec:** OAuth2 refresh-token rotation / concurrency
- **Issue:** refresh_access_token() reads the current refresh_token (line 109), POSTs to Schwab, then overwrites the stored tokens (line 125). There is no locking or atomic compare-and-swap. get_valid_access_token() (line 133) triggers a refresh whenever the token is near expiry, and multiple concurrent requests (FastAPI async handlers sharing the same stored token set) can enter refresh simultaneously. If Schwab rotates the refresh token on refresh (the code at line 123-124 explicitly anticipates a new refresh_token), the second concurrent refresh sends an already-consumed refresh token and receives invalid_grant, and its failure path returns False forcing a spurious re-auth; worse, whichever save_tokens commits last can clobber a valid newer token with a stale one. This produces intermittent authentication failures under concurrency.
- **Fix:** Serialize refresh with a lock keyed by provider (e.g. asyncio.Lock in-process plus a SELECT ... FOR UPDATE / advisory lock at the DB layer), and re-read tokens inside the lock so a caller that lost the race uses the freshly refreshed token instead of issuing a second refresh.

#### 59. 🟡 `MINOR` — get_connection_status can crash on a tz-naive expires_at (inconsistent with _is_near_expiry)

- **Location:** [src/infrastructure/auth/schwab_oauth.py:166](src/infrastructure/auth/schwab_oauth.py#L166)
- **Verdict:** CONFIRMED (2/2 verifiers)  •  claimed: moderate
- **Spec:** Timezone-aware expiry handling (self-consistency with _is_near_expiry)
- **Issue:** Line 165-166 computes `now > expires_at + timedelta(...)` where now is tz-aware (datetime.now(timezone.utc)). If expires_at is tz-naive, this raises 'TypeError: can't compare offset-naive and offset-aware datetimes' and the entire status call crashes. The author explicitly anticipated legacy/naive rows and guards for them in _is_near_expiry (lines 192-194 'Treat naive datetimes as UTC') but did NOT apply the same guard here, so the two code paths are inconsistent. get_tokens returns whatever the DB/driver yields (tz-naive under SQLite-backed tests or a pre-migration row), so this is a live crash path for the Settings UI status endpoint.
- **Fix:** Normalize expires_at to UTC-aware before the comparison in get_connection_status (reuse the same replace(tzinfo=timezone.utc) logic as _is_near_expiry), ideally by extracting a shared _as_aware(expires_at) helper and using it in both places.

#### 60. 🟡 `MINOR` — FRED response parsing crashes on missing 'value'/'date' keys instead of handling unexpected shapes

- **Location:** [src/infrastructure/vendors/fred.py:63](src/infrastructure/vendors/fred.py#L63)
- **Verdict:** CONFIRMED (1/1 verifiers)  •  claimed: moderate
- **Spec:** REQUIREMENTS.md FR3 (robust ingest); NFR Reliability
- **Issue:** The comprehension does obs['value'] (line 63) and obs['date'] (line 61) with direct subscripting. FR3 focus on parsing robustness: if FRED returns an observation object missing these keys (or a malformed/empty 'value' that is neither '.' nor a number, e.g. '' or whitespace), obs['value'] raises KeyError, or float(obs['value']) raises ValueError, aborting the entire ingest for the whole series rather than skipping the bad observation. FRED's own missing sentinel is '.' which is handled, but non-'.' blank/ND values do occur in some series.
- **Fix:** Use obs.get('value') / obs.get('date'), skip observations where value is missing, '.', or not parseable as float (guard float() in try/except), and log the count of dropped observations.

---

### P6 Migrations  (1 findings)

#### 61. 🟡 `MINOR` — Time-series indexes created ASC where DB-SCHEMA specifies DESC on the date column

- **Location:** [alembic/versions/0001_initial_schema.py:570](alembic/versions/0001_initial_schema.py#L570)
- **Verdict:** CONFIRMED (2/2 verifiers)
- **Spec:** DB-SCHEMA 3.3 and 3.4 (Indexes: (asset_id, bar_date DESC), (frequency, bar_date DESC), (obs_date DESC))
- **Issue:** DB-SCHEMA explicitly specifies these indexes with a descending sort on the date column: price_bars (asset_id, bar_date DESC) and (frequency, bar_date DESC) (§3.3), risk_free_series (obs_date DESC) (§3.3), and return_series (asset_id, bar_date DESC) (§3.4). The migration creates all four as plain ascending btree indexes (op.create_index(..., ['asset_id', 'bar_date']) etc. on lines 570-573), which also matches the ORM Index() definitions in market_data.py. In practice this is largely benign because a Postgres btree is scannable in both directions: a query like WHERE asset_id = ? ORDER BY bar_date DESC LIMIT N (the dominant 'most-recent-observations' access pattern for these tables) is still served efficiently by a backward scan of the ASC composite index. The deviation only becomes material if a query needs a mixed sort direction across the two index columns, which none of the documented query patterns require. The consequence is therefore a documentation/spec mismatch rather than a query-correctness or performance bug, but it is a real divergence from the ground-truth schema doc.
- **Fix:** If exact spec fidelity is desired, define these indexes with explicit descending ordering, e.g. op.create_index('ix_price_bars_asset_date', 'price_bars', ['asset_id', sa.text('bar_date DESC')]) and correspondingly sa.Index('ix_price_bars_asset_date', 'asset_id', sa.text('bar_date DESC')) in the ORM, so migration, model, and DB-SCHEMA agree. Otherwise, update DB-SCHEMA to drop the DESC qualifier and document that ascending indexes are intentionally used since backward scans cover the DESC query pattern.

---

### P7 Tests  (12 findings)

#### 34. 🟠 `MODERATE` — No round-trip / real-SQL coverage: session interaction tests assert against the same mock they inject, not persisted values

- **Location:** [tests/unit/infrastructure/persistence/repositories/test_assets.py:79](tests/unit/infrastructure/persistence/repositories/test_assets.py#L79)
- **Verdict:** CONFIRMED (1/1 verifiers)
- **Spec:** ENGINEERING-PRINCIPLES 'Testing Mindset'; review focus 'round-trip persistence, composite PK, incremental-dates query'
- **Issue:** test_get_by_id_returns_domain_object_when_found (line 84) injects an ORM SimpleNamespace via _mock_session and then asserts result.ticker == orm_row.ticker — i.e. it verifies only that _to_domain copies the ticker, which the pure mapping tests (lines 56-74) already cover. Because session.execute is fully mocked (line 32-37), no test in the persistence suite ever asserts that a value written via a repository create/add can be read back equal to the input (round-trip), nor that composite PKs, ordering (order_by bar_date), or the incremental get_latest_date query return correct results. The entire suite tests _to_domain plus 'the mock returns what I told it to return' — it does not exercise SQL. ENGINEERING-PRINCIPLES ('Tests document intended behavior', regression tests enabling safe refactoring) is not met for the layer whose whole purpose is SQL correctness; a broken WHERE/ORDER BY/JOIN clause would pass every test.
- **Fix:** Introduce integration tests using a real Postgres (testcontainers) or at minimum an in-memory engine, that create() an entity, commit/flush, then get_by_id() and assert every field round-trips equal to the input, plus a get_latest_date/get_prices test that inserts multiple dates and asserts correct max/ordering/range filtering. Keep the mapping unit tests, but stop relying on the mock's own return value as the assertion oracle.

#### 62. 🟡 `MINOR` — Turnover fallback test asserts only the lookup call, not that the constraint is actually ignored/applied

- **Location:** [tests/unit/commands/test_optimization.py:266](tests/unit/commands/test_optimization.py#L266)
- **Verdict:** CONFIRMED (1/1 verifiers)
- **Spec:** Key Constraint: 'Turnover constraint falls back to previous run if no snapshot'
- **Issue:** test_turnover_cap_no_snapshot_falls_back_to_latest_run sets get_latest_for_universe to return None and only asserts get_latest_for_universe was awaited. Per the spec, 'Turnover constraint falls back to previous run if no snapshot' and when no previous run exists the handler logs a warning and passes prev_weights=None (optimization.py:172-179). The test never asserts the resulting prev_weights behavior (that optimize_mvp was called with prev_weights=None), so a regression that, e.g., crashed or passed an empty array to the solver when no prior run exists would not be caught. There is also no test for the branch where get_latest_for_universe RETURNS a run and get_weights is used to build prev_weights.
- **Fix:** Assert optimize_mvp.call_args.kwargs['prev_weights'] is None in the no-prior-run case, and add a test where get_latest_for_universe returns a run with weights and assert prev_weights is the reconstructed array in asset_ids order.

#### 63. 🟡 `MINOR` — Dead/incorrect reference-universe mock: `uid != uid` is always False, so ref_asset_ids branch is unreachable

- **Location:** [tests/unit/commands/test_screening.py:96](tests/unit/commands/test_screening.py#L96)
- **Verdict:** CONFIRMED (1/1 verifiers)
- **Spec:** Screening requires exactly one reference (snapshot OR universe); reference constituents drive the comparison
- **Issue:** The helper sets universe_repo.get_asset_ids.side_effect = lambda uid: (ref_asset_ids if uid != uid else candidate_ids). `uid != uid` is always False for any UUID, so this lambda unconditionally returns candidate_ids and the ref_asset_ids parameter is never used. Consequently the handler's reference-universe path is always fed the SAME asset ids as the candidate pool, and no test can ever distinguish candidate assets from reference-universe assets. The exactly-one-reference validation tests pass, but the handler's ability to correctly load a DISTINCT reference universe's constituents (a real screening requirement) is never actually verified. The intent was almost certainly `ref_asset_ids if uid == reference_universe_id else candidate_ids`.
- **Fix:** Fix the side_effect to branch on the actual reference universe id (capture it in the command/handler) so ref_asset_ids is returned for the reference universe and candidate_ids for the candidate pool, then add a test asserting the reference universe's constituents are the ones passed to score_candidates.

#### 64. 🟡 `MINOR` — Several assertions are tautological ('is not None' / auto-generated ID) and do not verify a UUID or invalid-enum rejection

- **Location:** [tests/unit/domain/test_assets.py:53](tests/unit/domain/test_assets.py#L53)
- **Verdict:** CONFIRMED (1/1 verifiers)
- **Spec:** DB-SCHEMA line 19 (free-text not permitted); DATA-MODEL line 185 (sector null for non-equity)
- **Issue:** test_asset_id_auto_generated (line 53) and test_universe_id_auto_generated assert only 'is not None'; since asset_id has default_factory=uuid4 it can never be None, so these tests would pass even if the field produced a non-UUID or a constant. More importantly, the spec (assets.py docstring; DB-SCHEMA line 19 'Free-text classification is not permitted') mandates that asset_class/geography reject free-text values, but no test constructs an Asset with an invalid asset_class/geography string and asserts ValidationError — the enum-constraint enforcement (a stated FR-level rule) is unverified. The null-sector rule for non-equity assets (DATA-MODEL line 185) is tested only via default, not via an equity-with-sector vs bond-with-null contrast that would catch a mis-typed field.
- **Fix:** Assert isinstance(a.asset_id, UUID) instead of 'is not None'; add a test that Asset(..., asset_class='not_a_class') raises ValidationError and likewise for geography, to actually pin the constrained-enum requirement.

#### 65. 🟡 `MINOR` — from_full_matrix tests never exercise off-diagonal round-trip or unsorted asset_ids, so a broken upper-triangle build would still pass

- **Location:** [tests/unit/domain/test_assumptions.py:100](tests/unit/domain/test_assumptions.py#L100)
- **Verdict:** CONFIRMED (1/1 verifiers)  •  claimed: moderate
- **Spec:** DB-SCHEMA line 158 (upper-triangle storage i<=j); CLAUDE.md key constraint 'Covariance matrix stored as upper triangle only (i <= j)'
- **Issue:** CovarianceMatrix.from_full_matrix (src/domain/models/assumptions.py:106-116) builds entries by *index* order (asset_ids[i], asset_ids[j] with i<=j by position) and relies on CovarianceEntry to canonicalize by UUID. The two from_full_matrix tests only assert the entry COUNT (==3) and one diagonal value get_covariance(a,a)==0.04. They never assert the off-diagonal value (matrix[0][1]==0.01) nor the second diagonal (b,b==0.09), and both tests pass asset_ids that are already in sorted UUID order (a,b via uuid4 in one, _LOW,_HIGH in the other). Consequently the test that the matrix correctly maps cell (i,j)->cov and that canonicalization survives when asset_ids are supplied OUT of UUID order (index order != lexicographic order) is completely unexercised. A regression that read matrix[j][i], transposed indices, or dropped the swap would still make every assertion pass. This is the core upper-triangle invariant (DB-SCHEMA line 158: 'Store i <= j only; reconstruct symmetry') and it is not actually verified.
- **Fix:** Add a test that builds from_full_matrix with asset_ids deliberately supplied in reverse UUID order (e.g. asset_ids=[_HIGH,_LOW], matrix=[[0.09,0.01],[0.01,0.04]]) and assert get_covariance(_HIGH,_HIGH)==0.09, get_covariance(_LOW,_LOW)==0.04, AND get_covariance(_LOW,_HIGH)==0.01 (off-diagonal), so the index-vs-UUID canonicalization is genuinely covered. Also assert the off-diagonal value in the existing symmetric-matrix test.

#### 66. 🟡 `MINOR` — Enum completeness is not asserted; missing/extra members would go undetected

- **Location:** [tests/unit/domain/test_enums.py:37](tests/unit/domain/test_enums.py#L37)
- **Verdict:** CONFIRMED (1/1 verifiers)
- **Spec:** DB-SCHEMA lines 11, 14, 132, 133, 204, 273, 274
- **Issue:** The focus area calls for asserting enum completeness. These tests spot-check individual member values (AssetClass.EQUITY=='equity', Geography.US=='us', etc.) but never assert the full membership set of any enum against the spec. DB-SCHEMA line 11 defines asset_class as exactly {equity, fixed_income, commodity, real_estate, cash, crypto, other} and line 14 defines geography as exactly {us, developed_ex_us, emerging, global}, yet fixed_income, commodity, real_estate, cash, crypto, other, developed_ex_us, emerging, global are each never asserted. If a member were dropped or renamed (e.g. 'real_estate' -> 'realestate') the suite would stay green. RunType.FRONTIER_POINT/FRONTIER_SERIES, RebalFrequency.MONTHLY/QUARTERLY, BacktestStrategy.MVP_REBAL/EW_REBAL, CovMethod.SAMPLE, Estimator.EWMA/SHRINKAGE are similarly unasserted.
- **Fix:** Add a completeness test per spec-defined enum comparing {m.value for m in Enum} to the exact expected set from the schema, e.g. assert {m.value for m in AssetClass}=={'equity','fixed_income','commodity','real_estate','cash','crypto','other'} and likewise for Geography, RunType, Estimator, CovMethod, RebalFrequency, BacktestStrategy, OptimizationStatus.

#### 67. 🟡 `MINOR` — Sum-to-1 tolerance boundary and normalized-weight round-trip are untested; weak assertions let a broken validator pass

- **Location:** [tests/unit/domain/test_holdings.py:50](tests/unit/domain/test_holdings.py#L50)
- **Verdict:** CONFIRMED (1/1 verifiers)  •  claimed: moderate
- **Spec:** holdings.py docstring 'weights must sum to 1.0'; CLAUDE.md; DATA-MODEL (portfolio weights sum to 1)
- **Issue:** HoldingsSnapshot enforces abs(total-1.0) > 1e-6 (src/domain/models/holdings.py:50). The tests only cover exact-sum (0.6+0.4) valid and a gross violation (0.6+0.5=1.1) invalid. There is no test at the tolerance boundary (e.g. total=1.0+5e-7 must pass, total=1.0+1e-5 must fail), so an off-by-orders-of-magnitude tolerance regression (e.g. changing 1e-6 to 1e-2 or removing the check) would not be caught. Additionally test_holdings_snapshot_weights_sum_to_one_valid (line 50) asserts only len(positions)==2 rather than that the snapshot constructed successfully with those weights — it would pass even if the validator silently dropped/mutated positions. The from_market_values path is well tested, but the direct-construction invariant (the spec-mandated aggregate rule) is under-asserted.
- **Fix:** Add boundary tests: total just inside tolerance (0.9999996/0.0000004 or similar summing to 1.0+/-5e-7) must construct; total just outside (sum 1.00001) must raise. Strengthen the valid test to assert the actual weights survived (e.g. positions[0].weight==0.6).

#### 68. 🟡 `MINOR` — Unused import ReturnType and unused Frequency/date in fixture confuse intent

- **Location:** [tests/unit/infrastructure/persistence/repositories/test_assumptions.py:10](tests/unit/infrastructure/persistence/repositories/test_assumptions.py#L10)
- **Verdict:** CONFIRMED (1/1 verifiers)
- **Spec:** ENGINEERING-PRINCIPLES (keep code clean/testable)
- **Issue:** Line 10 imports ReturnType from enums but it is never referenced anywhere in the file (only Estimator, CovMethod, Frequency are asserted). Dead imports in a TDD-focused suite obscure which enums are actually under test and will trip linters configured to fail on unused imports.
- **Fix:** Remove ReturnType from the import on line 10 (and any other unused symbols), or add an assertion that exercises return_type mapping so the import is justified.

#### 69. 🟡 `MINOR` — Covariance upper-triangle retrieval and correlation math are never exercised (only the None/missing path is tested)

- **Location:** [tests/unit/infrastructure/persistence/repositories/test_assumptions.py:58](tests/unit/infrastructure/persistence/repositories/test_assumptions.py#L58)
- **Verdict:** CONFIRMED (1/1 verifiers)  •  claimed: critical
- **Spec:** DB-SCHEMA 3.5 (assumption_cov PK (assumption_id, asset_id_i, asset_id_j); 'Store i <= j only; reconstruct symmetry in application layer')
- **Issue:** DB-SCHEMA 3.5 mandates that covariance is stored as the upper triangle only (i <= j) and that 'when looking up cov(i,j), the application must check for both (i,j) and (j,i) or canonicalize the lookup'. The correlation matrix is derived in the repo via raw_corr = cov_annual / (sigma_i * sigma_j) with a [-1,1] clamp. Yet the only assumption-repo tests for these paths (test_get_correlation_matrix_returns_none_when_assumption_missing, line 58, and test_get_covariance_matrix_returns_none_when_assumption_missing, line 65) inject a mock whose scalar_one_or_none returns None, so both methods short-circuit at the existence check and return None. No test ever feeds actual cov entries or asset stats through the session mock. As a result the correlation division, the clamping, the sigma_by_asset lookup, and the symmetry-reconstruction requirement of the schema are completely uncovered; a regression that inverts the ratio, drops the clamp, or mishandles the (i,j)/(j,i) symmetry would pass every test in this file. This is the single most important behavior the persistence layer must get right and it is untested.
- **Fix:** Add tests that mock session.execute to return a real sequence of cov entries plus asset-stat rows (via result.scalars()), and assert: (a) get_covariance_matrix returns the expected entries, (b) get_correlation_matrix computes corr = cov/(sig_i*sig_j) for a known numeric case, (c) values outside [-1,1] are clamped, and (d) a cov entry with a missing sigma is skipped. Prefer an in-memory/containerized Postgres integration test to also cover the (i,j)/(j,i) symmetry reconstruction the schema requires.

#### 70. 🟡 `MINOR` — bulk_insert upsert (on_conflict_do_update) path and rowcount are never tested

- **Location:** [tests/unit/infrastructure/persistence/repositories/test_prices.py:59](tests/unit/infrastructure/persistence/repositories/test_prices.py#L59)
- **Verdict:** CONFIRMED (1/1 verifiers)  •  claimed: moderate
- **Spec:** DB-SCHEMA 3.2/3.3 composite PKs and upsert-on-conflict semantics; review focus 'upsert, composite PK'
- **Issue:** The review focus explicitly asks whether upsert behavior is exercised. SqlPriceRepository.bulk_insert builds a pg_insert(...).on_conflict_do_update over the composite index (asset_id, vendor_id, bar_date, frequency) and returns result.rowcount. The tests only cover the two early-exit branches: empty list returns 0 (line 59) and vendor_id-None raises ValueError (line 64). The actual value-mapping (dict construction), the on_conflict index_elements/set_ clause, and the rowcount return are never exercised. A bug such as a wrong conflict target, an incorrect column in the update set, or returning the wrong count would pass all tests. The same gap exists in test_returns.py (only test_bulk_insert_empty_list_returns_zero, line 40 — no upsert-path test at all).
- **Fix:** Add a test that passes a non-empty list of PriceBars, asserts session.execute is called with a statement whose on_conflict conflict target matches the composite key and whose set_ updates only mutable columns, and that the returned int equals the mocked result.rowcount. Ideally back this with an integration test against Postgres to prove the ON CONFLICT DO UPDATE actually upserts rather than duplicates.

#### 71. 🟡 `MINOR` — FredAdapter tests cover only the happy path — no error, rate-limit, or malformed-value simulation

- **Location:** [tests/unit/infrastructure/vendors/test_fred_adapter.py:34](tests/unit/infrastructure/vendors/test_fred_adapter.py#L34)
- **Verdict:** CONFIRMED (1/1 verifiers)  •  claimed: moderate
- **Spec:** P7 focus area: vendor tests must simulate retries/timeouts/rate-limit/parsing error paths, not just happy path
- **Issue:** Every test in this file patches adapter._client.get to return a 200 response with well-formed JSON. The adapter (src/infrastructure/vendors/fred.py:57) calls response.raise_for_status() and then does float(obs['value']) / 100 on every non-'.' observation. None of these failure modes is exercised: (a) an HTTP error status (raise_for_status raising HTTPStatusError, e.g. 400 bad api_key, 429 rate limit) is never simulated, so the propagation contract is untested; (b) a non-numeric, non-'.' value string (e.g. 'N/A' or '') would make float() raise ValueError and crash the whole ingest, yet no test asserts what happens; (c) a missing 'value' key would KeyError. The P7 focus explicitly requires vendor tests to simulate retries/timeouts/rate-limit/parsing error paths, and this adapter's tests simulate none of them.
- **Fix:** Add tests that (1) patch get to return a >=400 response and assert httpx.HTTPStatusError propagates from fetch_risk_free_series; (2) feed an observation with value='N/A' and assert the documented behavior (either it is skipped or a clear error is raised — and fix fred.py to guard float() accordingly); (3) simulate httpx.TimeoutException from get and assert it surfaces.

#### 72. 🟡 `MINOR` — No test covers a second 401 after refresh — the path that raises raw HTTPStatusError instead of AuthenticationRequired

- **Location:** [tests/unit/infrastructure/vendors/test_schwab_adapter.py:138](tests/unit/infrastructure/vendors/test_schwab_adapter.py#L138)
- **Verdict:** CONFIRMED (1/1 verifiers)  •  claimed: moderate
- **Spec:** P7 focus area: vendor tests must simulate retry/auth error paths, not just happy path
- **Issue:** test_fetch_price_history_retries_on_401_and_succeeds only exercises the case where the retried request returns 200. In src/infrastructure/vendors/schwab.py:_get, if the retried request ALSO returns 401 (refresh succeeded per oauth but the new token is still rejected), the code falls through to response.raise_for_status() and raises a raw httpx.HTTPStatusError — NOT the AuthenticationRequired that callers (and IngestPricesHandler) expect for auth problems. This asymmetric behavior is never asserted, so a regression that leaks a raw httpx error to the command layer would go undetected. Similarly there is no test for a 500/5xx response, so the general error-propagation contract of _get is untested.
- **Fix:** Add a test where both the initial and retried get() return 401 with refresh_access_token=True, and assert the intended exception type (decide whether it should be AuthenticationRequired and, if so, fix _get to classify a post-refresh 401 as AuthenticationRequired). Add a 500-response test asserting HTTPStatusError propagates.

---
