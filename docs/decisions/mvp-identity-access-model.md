# MVP Identity and Access Model

**Status:** Accepted for MVP  
**Decision date:** 2026-11-30  
**Scope:** Initial Video Engines deployment

## Context

The initial deployment is operated by one person. Building a full multi-user administration and approval system now would add complexity without serving an immediate need. At the same time, the platform may eventually be used by multiple people and channels.

## Decision

Adopt a **single-user MVP with a multi-user-ready architectural boundary**.

For the MVP:

- One user account is provisioned for the project owner.
- The project owner is the sole human operator and final owner approver.
- Authentication is retained; access is not made public merely because the deployment starts with one user.
- The application/API should treat the authenticated user as an identity/principal rather than hard-coding business logic around a person's name or email.
- Keep authentication and authorization responsibilities behind clear application boundaries so future expansion does not require redesigning unrelated domains.

Do not build the following in the MVP:

- User invitations or self-service registration
- User/role administration UI
- Multi-user role and permission matrix (RBAC)
- Per-channel owner assignment
- Delegation, owner reassignment, or approval hierarchy
- Multi-user collaboration features

## Future-ready boundary

The design should avoid assumptions that only one identity can ever exist. Stable internal user/principal identifiers and explicit actor attribution may be used where needed. This is an extensibility boundary, not authorization to build a general identity platform or multi-user feature set now.

Future multi-user support requires a separate design decision covering, at minimum, account lifecycle, roles/permissions, channel ownership, delegation, audit requirements, and recovery procedures.

## Consequences

- MVP authentication and operations remain simple.
- The project owner is the only approver for owner-level decisions during the MVP.
- Religious-content review still requires both a knowledgeable subject-matter reviewer and final approval by the project owner.
- Multi-user ownership and channel-level approval configuration are explicitly deferred.
- No database schema, API endpoint, invitation flow, or RBAC implementation is prescribed by this decision record.

## Revisit trigger

Revisit this decision when another person needs an account, a channel needs a different owner, or responsibility for approval must be delegated. Do not preemptively implement those capabilities before that need is confirmed.
