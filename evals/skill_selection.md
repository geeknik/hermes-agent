# Offline skill selection benchmark

Does a wider skill index help a selector choose the right academic skill? Each of
[41 fields](skill_selection_cases.json) has one synthetic task and one everyday
request with similar wording that should get no academic skill. All 82 tasks
run against the same catalog at description limits of 60, 96 and 120 characters.

## Run the lexical control

From the checkout root in the Hermes Python environment, supply a private UTF-8
JSON array with one object per indexed skill. Include every target and the other
skills that compete for selection. Use the full, unclipped descriptions. Each
object has exactly two fields, as in this example record.

```json
{"name":"graph-theory","description":"Graphs, matchings and connectivity"}
```

```sh
python -m evals.skill_selection CATALOG.json
```

The command reads only the supplied data and bundled cases. It never contacts a
model, runs a skill, changes the profile or saves prompts. Keep the input files
outside the checkout. The report contains aggregate counts.

The control counts distinct words shared by the task and each skill's name and
clipped description. It case-folds text, ignores words under three letters and
removes a fixed list of common words. A unique highest positive score wins.
Ties and zero overlap return `NONE`. This measures lexical overlap alone.

## Score an independent local selector

Use `evals.skill_selection.prompts(catalog)` with the decoded catalog array.
It yields `(case_id, width, text)` for each of 246 requests, grouped by width.
Only pass `text` to the selector. **The ID contains the answer.** Treat prompts
as private and descriptions as untrusted. Use a local runner with no tools or
network access, no prompt logging and a fresh conversation per request. Keep
the model, decoding settings, seed, catalog and benchmark revision fixed.
Check the context limit fits the widest prompt without truncation.

Save a JSON array of records like this one outside the checkout. Keep the raw
answer in `choice`, without extracting names from explanations.

```json
[{"id":"graph-theory:positive","width":60,"choice":"graph-theory"}]
```

```sh
python -m evals.skill_selection CATALOG.json --predictions PREDICTIONS.json
```

The scorer rejects duplicate or unknown case and width pairs. It trims outer
whitespace and accepts only an exact catalog name or `NONE`. Missing and
invalid answers count as misses.

## Read the report

- Divide `correct` by `cases` separately for `positive_top1` and
  `negative_abstention`. Check `received` and `valid` for coverage.
- `gained_vs_60` and `lost_vs_60` count changes in correctness among cases
  with valid responses at both widths. Check `paired_valid_vs_60` before
  interpreting the difference.
- `index_chars` counts one rendering of the full sorted index. The benchmark
  collapses whitespace and uses Hermes's word-boundary clipping helper.
  `prompt_chars_total` counts all synthetic prompts at that width before any
  chat template or prefix caching. Token cost depends on the model.

The simplified index omits live category handling and conversation context.
One example per field cannot settle ambiguous labels or establish real-world
benefit. Compare with observed skill use and reviewed task outcomes before
changing a default.
