---
owns: how a team requests a virtual key for a use case.
open-when: before calling a model for a new use case.
---

# Request a virtual key

A virtual key identifies one use case. Two use cases never share a key.

## Prerequisites

The use case is declared: see [Declare a use case](../onboarding/declare-use-case.md).

## Steps

1. Open a ticket in the `AI-RUN` queue with the use case number and the list of models.
2. The platform team creates the key and sends it through the secret vault.
3. Store the key in the secret store of the application. Never commit it.

## Verification

Call `GET /v1/models` with the key. The answer lists the models granted to the use case.
