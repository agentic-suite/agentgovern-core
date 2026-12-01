# PRD 26 — Ownership

> **BLUF:** one owner holds every role for 0.1.x. 0.1.0 ships every must requirement in [PRD 05](05-features.md) marked 0.1.0, and 0.1.1 every must marked 0.1.1. A gate in [PRD 07](07-success-metrics.md) is never weakened. A must or a gate moves to a later release only through a decision recorded in [PRD 10](10-decisions.md), keeping its id and target.

## 1. Roles

| Role | Holder |
|---|---|
| Product, PRDs, release decisions | Project owner |
| Policy, approval-rule and stop-config signer | Project owner (signing rules in DE-85) |
| Threat-model review | Project owner; an independent review is recommended before outside users rely on it |
| Security contact (`SECURITY.md`, `security.txt`) | Project owner |
| Approver study pre-registration (AP-80) | Project owner |
| Release signing key holder | Project owner |

## 2. Rules

- 0.1.0 and 0.1.1 each ship their musts and pass their gate rows; a gate green in 0.1.0 stays green in 0.1.1.
- If a release cannot ship all of its musts, it cuts in a named order recorded in [PRD 10](10-decisions.md) (D-71), and each cut is recorded as a decision before work on the cut item stops. Nothing is cut silently.
- Should and could items move to later releases in the order of [PRD 09](09-roadmap.md); they never displace a must.
- Open questions in [PRD 10](10-decisions.md) are settled by the owner and recorded there as decisions before the work that depends on them starts.
