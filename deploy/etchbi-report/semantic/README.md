# Team definitions

Keep one JSON file per approved table or view in this folder. Copy the
[template](TEMPLATE.md) and add a matching Markdown note for context if needed.
Review changes in your team's approved Git repository. Keep exports, credentials,
personal records and query logs out of Git. The [four-site example](example.semantic.json)
uses fictional data.

Before querying, `/etchbi-report` reads the matching files to interpret a question.
They grant no access. Confirm that definitions still apply to the requested period.
These plain JSON objects use Open Semantic Interchange concepts.

- `source` identifies the relation. `grain` says what one row represents.
  `date_column` and `time_zone` define reporting days.
- Key `dimensions` and optional `fields` by output column. Explain labels and keys.
- Key `metrics` by column or business term. Document the plain-language `formula`,
  `unit`, display `format`, whether it is `additive`, and null handling.
  For rates, identify both additive columns as `numerator` and `denominator`.
- Record `exclusions` and `caveats` as text or lists of text.

The [builder](../README.md) copies descriptions, units, formulas, exclusions and
caveats into definitions, including terms absent from the rows. Review the whole
file for export approval. Explicit spec definitions win. Set source, grain and
views in the spec. The builder never executes formulas or filters rows.
