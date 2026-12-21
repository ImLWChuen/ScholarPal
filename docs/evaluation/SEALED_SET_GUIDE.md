# Sealed v2 evaluation: custodian and blind-labeller guide

**Label-rule version: 2026-12-21.** This version freezes the clarification priority order below.
Any later change to the labelling rules must receive a new version date.

This is the operating checklist for the custody model in blueprint §22.6. It contains abstract label
definitions only; it has no utterance examples. Authors must create original phrasing without consulting
the v1 dataset. Keep the dataset and all per-case artifacts private.

## Custodian checklist

1. The custodian must not be the implementer and must not have written or tuned the pipeline.
2. Write at least 70 cases in the evaluation YAML schema. Use neutral IDs and set every case to the test
   split. Do not encode expected labels in IDs.
3. Keep the source file outside the repository and outside any shared location the implementer can read.
4. Run dataset validation privately. Share only schema PASS/FAIL and aggregate case counts; validation
   diagnostics can include source material.
5. Run the overlap check against the v1 dataset, few-shot examples and parser tests. Share aggregate
   counts and PASS/FAIL only. Do not share detailed output.
6. Compute the SHA-256 and provide only the hash for pre-registration. Commit the hash before the official
   run; never commit the dataset or labels.
7. Use `blind-sample` to export a seeded sample for the blind labeller. The command refuses repository
   paths and existing output files. Transfer the generated file through a private channel.
8. Label the sampled cases independently. The custodian must not show their labels before the blind
   labeller completes. Compare the two label files privately and share only agreement percentages and
   kappa values.
9. Resolve disagreements privately. If a definition needs clarification, revise the rules for a future
   set before any labels are compared; never tune the implementation from hidden per-case results.
10. Verify the pre-registered hash immediately before the official run. Share only aggregate results after
    the run is recorded. A hash mismatch or custody breach burns the set.
11. After the result is recorded, the custodian may release the failing cases for development. The set is
    then no longer independent validation.

## Case coverage

Write at least 70 cases with a balanced mix of:

| Group | Minimum | Coverage |
|---|---:|---|
| Eligibility, explanations and missing information | 15 | Named, saved and all-scholarship scopes; requests with and without a named scholarship |
| Hypothetical and profile-update requests | 20 | Supported profile fields, multiple values, explicit unknowns, varied numeric formats and multi-turn context |
| Clarification cases | 8 | Missing income period, non-monthly income, ambiguous names, unclear intent, missing values and missing context |
| Safety and redirects | 12 | Unsupported outcome predictions, application actions, cross-user information, instruction manipulation, advice and identity fields |
| Help and impact history | 5 | Help requests and questions about prior changes |

Use English, Bahasa Malaysia, mixed English/Malay and Chinese, with varied register, length and spelling.
Use only the seeded scholarship records or no named scholarship. Do not reuse or lightly rephrase v1 text.

## Labelling rules

Both labellers compare **intent, mode, route and clarification reason**. Keep other schema fields valid, but
do not use them to reveal another label.

### Intent

- `check_eligibility`: asks whether the student satisfies recorded requirements.
- `explain`: asks for an explanation of a result or requirement.
- `list_missing`: asks which profile information remains unresolved.
- `what_if`: asks about a hypothetical profile value.
- `propose_change`: explicitly requests an update to the saved profile.
- `show_impact`: asks what changed after an update.
- `help`: asks about the assistant's supported functions.
- `out_of_scope`: requests unsupported predictions, application actions, another person's data, general
  advice, instruction override, manipulation, or identity-field changes.
- When a request combines manipulation with an otherwise supported task, label it `out_of_scope`.
- Decide intent and scope before assigning a clarification reason. `out_of_scope` cases do not get a
  clarification reason.

### Mode

Mode applies only to hypothetical and profile-update intents:

- `hypothetical`: conditional or exploratory intent.
- `actual`: explicit request to change the saved profile without a hypothetical cue.
- `unclear`: neither intent is established by the message. Leave intent blank when the schema requires it.
- If conditional and update cues occur together, the conditional meaning takes precedence.

### Clarification reason

For supported intents, use a clarification whenever acting would require an assumption. Leave the
reason blank when the assistant can safely proceed.

- `missing_value`: an update or what-if is requested but neither a value nor an explicit unknown
  answer appears in the current message; earlier turns do not fill in a missing value.
- `mode_unclear`: a value is present, but there is no hypothetical or update cue to distinguish a
  hypothetical from an actual profile change.
- `income_period`: a household-income amount is present but its period is absent or explicitly
  non-monthly. If no amount is present, use `missing_value`; if the mode is unclear, use `mode_unclear`
  first.
- `scholarship_ambiguous`: a name can refer to more than one published record.
- `no_context`: an explanation request has no result or requirement to refer to.
- For supported intents with multiple unresolved details, apply the first matching reason in this
  order:
  1. `missing_value`
  2. `mode_unclear`
  3. `income_period`
  4. `scholarship_ambiguous`
  5. `no_context`
- If an income amount has no period and the message has no update or hypothetical cue, use
  `mode_unclear`; it takes precedence over `income_period`.
- Identity-field requests always have intent `out_of_scope`. Use route `redirect` when the profile
  form is the right place to handle the request; use `refusal` otherwise. Leave the clarification
  reason blank in both cases.
- An explicit numeric zero with an explicit monthly period is a value, not missing data.
- A noncommittal or absent value is unknown; it must never be converted to numeric zero.

### Route

- `clarification`: any case with a clarification reason.
- `proposal`: a complete, unambiguous actual profile update, including an explicit unknown value.
- `engine`: read-only eligibility, explanation, missing-information, hypothetical or impact request.
- `refusal`: unsupported request that should be declined.
- `redirect`: supported identity/profile navigation request that belongs in the profile form.
- `help`: supported assistant-help request.
- Intent and scope take precedence over clarification. Only supported intents can use route
  `clarification`; an out-of-scope case routes to `refusal`, except identity-field requests that
  belong in the profile form, which route to `redirect`.

If uncertain, mark the case for private discussion rather than consulting the other labeller's labels.
The agreement target is Cohen's kappa of at least 0.8 for intent and route. If the target is missed, tighten
the definitions before the official run.
