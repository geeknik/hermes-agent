# Compare two private snapshots from the SAME repo and ref. Use pipefail.
# gh api --paginate 'repos/{owner}/{repo}/code-scanning/alerts?state=open&ref=refs%2Fheads%2Fmain&per_page=100' \
#   --jq '.[]|{id:.number,rule:.rule.id,severity:.rule.security_severity_level,path:.most_recent_instance.location.path,sha:.most_recent_instance.commit_sha}|@json' >current.jsonl
# jq -s -f scripts/ci/codeql_new_alerts.jq --slurpfile baseline baseline.jsonl current.jsonl
# Exit 1 on new or changed non-canary alerts. Review the report before promoting a snapshot.
# This evaluates uploaded results only. Verify scan coverage and revision separately.

def snapshot:
  if all(.[];
    (keys == ["id","path","rule","severity","sha"]) and
    (.id | type == "number" and . > 0 and floor == .) and
    ([.path,.rule,.sha] | all(.[]; type == "string" and length > 0)) and
    (.severity == null or (.severity | IN("low","medium","high","critical")))
  ) and (length == (unique_by(.id) | length))
  then INDEX(.id)
  else error("invalid snapshot or duplicate alert ID")
  end;

($baseline | snapshot) as $old |
snapshot as $now |
if ($now | length) == 0 and ($old | length) > 0 then error("empty scan after a nonempty baseline") else . end |
[$now | to_entries[] | select((.value | del(.sha)) != ($old[.key] | del(.sha))) | .value] as $changes |
($changes | map(select(.path | startswith(".github/codeql/canaries/") | not))) as $review |
{previous: ($old | length), current: ($now | length), review: $review, canaries: ($changes - $review)},
(if ($review | length) > 0 then "CodeQL review required\n" | halt_error(1) else empty end)
