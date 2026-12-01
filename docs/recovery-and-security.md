# Branch recovery and security audit

## Repository comparison

The integration checkout started from `feat/m3-aws-proofgap` at `2cd713e`. The local recovery reference is `recovery/lifeanchor-before-final`. The original working copies, including the separate checkout with unfinished database changes, were preserved. The common ancestor between the release baseline and the divergent team branches below was `0399a08`. No `feat/m4-ui-n8n` ref was advertised by GitHub when the audit ran.

| Branch and audited head | Source and working components | Conflicts and recovery decision |
| --- | --- | --- |
| `dev` · `0399a08` | Initial FastAPI and stdio MCP layout, vanilla frontend, fixture lifecycle and draft UI | Single shared-state prototype with SQLite and unauthenticated routes. Retained the same-origin serving and zero-build frontend approach. |
| `main` · `94cceab` | Larger frontend, OAuth read and write tools, seller test bot, email analysis, n8n example, AWS deployment files | API and ownership model diverged. The current public health route reported SQLite. The legacy n8n workflow polled old open-case endpoints and write-capable email tools could deliver mail. Used the workflow’s schedule pattern and integration-health idea while retaining the authenticated backend, user-approved unsent drafts, and read-only Gmail. |
| `codex/lifeanchor-whackiest-20261201` · `8f19f6e` | Earlier integration UI, read-only Gmail prototype, jury README and workflow tooling | Shared legacy state and route contracts overlap with main. Recovered the integration-status screen concept and case activity inspector through the owner-scoped API. |
| `ui/clean-ux-redesign` · `ced2187` | Newly published frontend with case filtering, three views and a dedicated inspector. Its AWS template adds a one-day RDS backup setting. | The frontend uses the legacy endpoints and has no account Bearer session. The final app preserves the case filters and dedicated inspector with owner-scoped contracts. The legacy infrastructure template was not applied. |
| `feat/m1-gemini-voice` · `b15c42b` | Gemini structured intent and evidence, deadline and quote grounding, narration and follow-up drafts, hardening tests and compatibility notes | Recovered the latest four AI modules and compatible test harnesses. The branch’s voice prototype overlaps with Member 3’s existing endpoint, which owns the private cache and text fallback. |
| `feat/m2-gmail-qa` · `52da139` | Canonical Gmail tools, read-only OAuth client, dedicated mailbox profile check, source-mode adapter, normalized fixtures and bridge QA | Standalone branch expects the original persistence and bridge. Retained the canonical adapter and stdio Gmail server already integrated in Member 3, plus a separate live child environment and targeted release fixtures. |
| `member-3` · `0b7a59d` | Working manual and scheduled routes, migration-backed LifeLedger, deterministic ProofGap, promised-date persistence, AWS storage and audio | Direct ancestor of the release baseline. The promised-date fix is included. |
| `feat/m3-aws-proofgap` · `2cd713e` | Verified PostgreSQL, auth, owner scope, services and synthetic reset; still served the older UI and gated the live Gmail HTTP path | Selected as the baseline. Kept its migrations, amount precision, ownership checks, leases, storage helper and audio endpoint. Rebuilt the merged UI around these contracts. |
| `demo` tag · `a5d970e` | Early FastAPI test-client milestone | Archived reference for the original prototype. Current tests exercise the later backend and browser flows. |

### Selected component sources

| Component | Retained source |
| --- | --- |
| Persistence, JWT, lifecycle, scheduling, private storage, voice | `2cd713e` and its Member 3 ancestors. |
| Gemini schemas, grounding, explanation, narration | Recovered `backend/ai/email_envelope.py`, `gemini_client.py`, `grounding.py`, and `narration.py` from Member 1 at `b15c42b`. |
| Canonical Gmail tools, live OAuth client and fixture adapter | Member 2 at `52da139`, already present in the Member 3 baseline, connected to the final API only when the dedicated owner and provider configuration qualify. |
| Website and n8n | Kept the existing same-origin vanilla frontend and FastAPI routes. Added the responsive workspace and rewired the workflow example to the current scheduler endpoint. |

## Security findings

- The integrated browser uses a short-lived Bearer JWT in session storage. The same-origin app uses a restrictive Content Security Policy and renders escaped case content. Login and case errors contain a safe message and a request ID. CORS continues to require explicit trusted origins.
- LifeLedger accepts the account UUID in backend-generated MCP metadata. PostgreSQL composite foreign keys bind evidence, jobs and approvals to the case owner. Direct IDs and user-supplied prompts cannot choose an account. Scheduler credentials have a separate scope.
- Only the separately configured live Gmail subprocess receives OAuth secrets. It verifies the actor, exact `gmail.readonly` grant, and dedicated mailbox profile. Observed live email headers are insufficient to establish sender authority for ProofGap. Keep the shared deployment in demo mode until that provider grant and mailbox owner are verified in staging.
- The synthetic matching bank fixture has a known fixture identity, a matching independent merchant reference, a valid date, currency and amount. Its corroborated result remains labeled **Simulation** in the dashboard, case, and narration. Live/demo cannot be mixed on a saved case.
- The Git audit covered tracked filenames, reachable Git objects and changed files for environment files, private keys, AWS and Google credentials, JWTs, OAuth and API token patterns. It identified no exposed credentials. The historical `newAnchor/data/lifeanchor.sqlite3` contained zero cases and zero actions. It is absent from the integrated tree. Local provider configuration stayed outside source control.
- The hosted ingress still needs a rate limit for public registration and login before general traffic. AWS bucket policy enforcement and signed-link expiry require a live staging test. A presigned link grants temporary access to its holder.
- The public Render URL serves the separate legacy app. Legacy send and seller-bot features were excluded from this release because case approval is a record-only action. Treat test data and credentials on the legacy deployment separately.

## Landing asset

The generated editorial image is stored at `frontend/assets/headphone-return.jpg`. Built-in image generation used a realistic 4:3 photo of charcoal-blue headphones on a plain return box on a mist-blue desk. The prompt called for a blank shipping slip, no text or branding, soft daylight, and space for the order-example overlay.
