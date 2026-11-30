# PRD 26 — Ownership

> **BLUF:** one owner holds every role for 0.1.0. Every must requirement in [PRD 05](05-features.md) ships in 0.1.0; nothing is cut to fit, and the gate in [PRD 07](07-success-metrics.md) is never weakened.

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

- 0.1.0 ships every must requirement and passes every release gate.
- Should and could items move to later releases in the order of [PRD 09](09-roadmap.md); they never displace a must.
- Open questions in [PRD 10](10-decisions.md) are settled by the owner and recorded there as decisions before the work that depends on them starts.
