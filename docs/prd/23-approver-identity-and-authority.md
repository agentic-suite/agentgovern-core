# PRD 23 — Approver Identity and Authority

> **BLUF:** an approval is worth what its approver's identity and authority are worth. agentgovern records who answered, how they were authenticated, under which authority, and at which assurance tier, and rejects answers that do not meet the class's rules. Requirements are AP-20–AP-31 in [PRD 05](05-features.md); this PRD states the model.

## 1. Who may answer

| Rule | Default |
|---|---|
| Roster per action class | Named approvers; a channel-wide roster needs explicit config, is recorded with the channel id, and the card says "anyone in <channel> can answer" |
| Self-review | Denied for irreversible classes (the requester cannot approve their own request); allowed elsewhere only by config, recorded as `self_review=allowed` |
| Machine approvals | Off; a delegate automation under a narrower policy is a could, recorded `approved-by-machine` with the delegate policy id |
| CI | Never decides; a pipeline approving its own action is self-review |
| Stops | Any authorized operator may raise a stop; `--all` needs the local OS principal that owns the store; remote triggers are capped at `agent` |
| Revocation | Never gated; any operator may revoke; the record is the governance |
| Headless container (0.1.1) | No OS user: the roster is a signed roster file on the mount, and each approver is identified by the identity their channel verifies, such as the sender of a signed webhook callback ([PRD 10](10-decisions.md) D-76) |

## 2. How they are authenticated

| Channel | Principal | Assurance |
|---|---|---|
| Terminal | OS user and TTY ownership; `--as` only with explicit config, recorded as an assumed principal | T1 |
| Desktop notification + terminal | Wake-up only; the answer happens in the terminal | T2 |
| Chat (Matrix, Slack, Teams) | Platform user id from a signature-verified callback, plus roster | T3 |
| Step-up | A second factor (platform-verified user or OS session plus an authenticator code) | T4 |
| Quorum | Two or more distinct principals | T5 |
| Local identity plugins | OS user (default), SSH principal, git signer against a keyring, OIDC device flow; passkeys later | Mapped to a tier |

Shared sessions (tmux attach, shared logins) are detected where possible and flagged "weaker attribution"; `sudo` records both effective and invoking user.

## 3. Under which authority

- Each class may require a minimum tier; a lower answer is rejected `insufficient_provenance`.
- Dual control: a quorum of distinct approvers, optionally by role (security + service owner, on-call + owner) with a deny-veto role.
- Break-glass: a time-boxed elevation with a required reason; it never bypasses dual control or the human-gate class.
- Grants and standing rules carry an owner, a scope and an expiry; answers they produce record `authorization.source=human-remembered` and the grant id.

## 3a. Delegation and service mode

- An approval inside a subagent or delegated agent carries the parent run; the card shows the chain; a grant to a parent covers a child only if it says so.
- Service mode (after 0.1.0) adds SSO (OIDC, SAML), SCIM roster sync and roles: `approver` answers, `auditor` reads and exports, `admin` configures, `owner` sets class policy. An admin cannot approve unless on the roster.
- Machine approvals (could) are recorded and shown as `approved-by-machine` with the delegate policy id, never as a human.

## 4. What is recorded with every answer

`principal`, `channel`, `tier`, `claim_id`, `at`, `value`, `rationale_hash`, constraints and edits applied, `self_review` status, and the roster and policy versions in force. The rationale is hash-bound into the chain.

## 5. What it does not prove

That the answer was a good one. agentgovern proves an authorized, authenticated principal gave this answer to this exact action at this time.
