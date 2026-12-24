# ADR 0004: Argument policy and untrusted text

- **Status:** Accepted
- **Date:** 2026-12-23

## Context

A model that reads injected text may obey it. The runtime has to block the action anyway. The allowed email domain was a regex inside one tool, so it could not be configured or rechecked.

## Decision

- `policies/` holds allowlists keyed by argument name (`recipient`, `table`), applied to every tool. A new tool that uses one of these names is covered without extra code.
- Domains match exactly: no subdomains, suffixes or case folding. The default is `example.com`. Tables default to none. No current tool takes a table name.
- The check runs in `validate`, and again in `execute` just before the tool runs.
- A run stores its policy when it is created. On resume, the policy in force is what both the stored policy and current settings allow. Settings can tighten a paused run but never loosen it.
- Tool output, tool arguments and validation errors all go to the model inside one `<untrusted>` block, with angle brackets escaped. Arguments and errors are included because the model can repeat injected text in them.
- A tool failure ends the run, so its message never reaches the model.
- Tools marked `private` have their output left out of printed run results.

## Alternatives considered

- **A policy declared on each tool:** more explicit, but forgetting it leaves a tool unprotected.
- **Current settings only:** simpler, but editing `.env` could widen a run that is already waiting for approval.
- **Detecting injection text:** easy to evade, and it does not limit what an obeyed instruction can do.

## Consequences

- An argument with a different name, such as `to`, is not covered. Reviewers must check argument names on new tools.
- The policy does not judge email bodies sent to allowed domains. Approval is the control for those.
