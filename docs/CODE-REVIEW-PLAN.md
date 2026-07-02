Phased Code Review Plan
Phase 1: Domain Models & Enums (Foundation)
Files: src/domain/models/ (10 files, ~1,475 lines)

Why first: Everything else depends on these. Incorrect types, missing validations, or wrong relationships here cascade everywhere. Review for:

Pydantic model correctness and field constraints
Enum completeness vs. spec (REQUIREMENTS.md, DATA-MODEL.md)
UUID usage, date handling, nullability
Alignment with DB-SCHEMA.md
Phase 2: Repository Interfaces & Implementations
Files: src/domain/repositories/ + src/infrastructure/persistence/ (~4,050 lines)

Why second: The data access layer must faithfully implement the abstractions. Review for:

Interface completeness (do implementations cover all abstract methods?)
ORM model alignment with Alembic migrations
Query correctness (N+1 issues, missing eager loads, index usage)
Async patterns (session lifecycle, connection leaks)
Phase 3: Domain Services (Core Business Logic)
Files: src/domain/services/ (5 files, ~2,237 lines)

Why third: This is where the math and business rules live — highest risk for correctness bugs. Review for:

Numerical correctness vs. DATA-MODEL.md formulas
Edge cases (empty inputs, singular matrices, infeasibility)
CVXPY constraint formulation
Screening signal weights and composite scoring
Drift detection and backtest rebalancing logic
Phase 4: Command Handlers & Router
Files: src/commands/ (11 files, ~2,124 lines)

Why fourth: Orchestration layer — should be thin wiring between API and domain. Review for:

CQRS compliance (commands don't read, queries don't write)
Dependency injection correctness
Error handling and HTTP status codes
Input validation (Pydantic schemas match API-CONTRACT.md)
Phase 5: Infrastructure — Vendors & Auth
Files: src/infrastructure/vendors/ + src/infrastructure/auth/ (~676 lines)

Why fifth: External integrations are isolated, so review independently. Review for:

OAuth2 flow security (token storage, refresh logic)
API client error handling (retries, timeouts, rate limits)
Secret management (no hardcoded keys)
Response parsing robustness
Phase 6: Database Migrations
Files: alembic/versions/ (4 migrations)

Why sixth: Verify schema matches the ORM models and spec. Review for:

Migration correctness and reversibility (downgrade paths)
Index coverage for common query patterns
Constraint completeness (FKs, unique, check constraints)
Alignment with DB-SCHEMA.md
Phase 7: Test Suite
Files: tests/ (55 files, ~9,677 lines)

Why last: Tests validate everything above, so review them after understanding what they're testing. Review for:

Coverage gaps (untested paths, missing edge cases)
Test quality (are assertions meaningful, not just "doesn't crash"?)
Fixture correctness (do mocks match real interfaces?)
Async test patterns (proper session/event loop handling)
Approach for Each Phase
For each phase I would:

Read every file in the layer
Cross-reference against the relevant spec docs
Flag issues by severity (critical / moderate / minor)
Provide specific fix recommendations with file:line references