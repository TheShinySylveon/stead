# From a small issue to a merged PR

Start with [a local workspace](getting-started.md). You can save and reopen
plain Markdown without a GitHub login or a model. The factory is optional:
try it on a small issue in a disposable repo, with no private files in the
checkout and a person responsible for the spec and PR.

## What happened in a real run

In November 2026, we asked Stead to add `contribution list --count`: count
matching contributions using the same filters as the list, including when
there are no matches. The request was a **local** issue in the dogfood store;
[PR #179](https://github.com/TheShinySylveon/stead/pull/179) is the public
artifact. The local issue number, 111, is not a link to a GitHub issue.

1. **Draft.** `qwen3.8-flash` found the existing SQLite query and proposed
   reusing its filters. It also invented a `--limit` flag that this command
   didn't have. The spec checks didn't catch that.
2. **Correct and approve.** A person deleted the unsupported criterion and
   approved the edited spec. Stead binds approval to the exact spec body;
   editing it again requires fresh approval.
3. **Build and verify.** Arete 27B implemented the count in an isolated branch
   and added five tests. Checks passed on the first attempt. We separately
   verified that the new tests failed with the old code and checked the counts
   against an independent SQL query. No one edited the build's code by hand.
4. **Open, review, and merge.** Stead opened the PR and GitHub CI passed. It
   skipped the issue comment because the source issue was local-only. A person
   authorized the merge separately; opening the PR did not merge it. A later
   sync wrote the merged outcome back to the local record.

| What we measured | Result |
| --- | --- |
| Qwen draft of this issue | Under a minute in the earlier draft run; the re-draft used for the merged build wasn't timed separately in the ledger |
| Arete build that produced the PR | 1,215 seconds (about 20 minutes), 16 steps, no repair rounds |
| Human work | Spec correction and approval, correctness review, separate merge authorization |
| Total elapsed time and cost | Not measured; the build time is not the full turnaround, and a local model is not cost-free |

The [dogfood ledger](dogfood.md#full-loop-with-a-model-draft-2026-11-27-the-number-that-was-missing)
has the longer account. This was **Qwen drafting and Arete building**. Later
Alpha rehearsals used hosted Qwen to build two green **draft** PRs in a private
sandbox. They were not merged, and they are not evidence of a DeepSeek build
reaching merge. See the [pilot model setup](models.md#qwen-and-deepseek-pilot-setup)
for the current role bindings and [what leaves the machine](trust.md#what-leaves-the-machine)
before enabling hosted models.

## When to use Stead

| If you mainly need… | Start with… |
| --- | --- |
| Notes and tasks you can read and edit anywhere | Plain Markdown or your existing notes tool. You don't need a factory for this. |
| One coding change with the context already in your head | A standalone coding agent. A separate spec store and run ledger may not help. |
| Repeatable work across repos, where the next run should know what was approved, tested, and delivered | Stead. Keep the Markdown locally, approve an exact spec, and give each repo its own publish limit. |

For the Alpha, start model-free. If you try the factory, use on-demand builds,
open a draft at most, and review and merge in GitHub yourself. See
[Factories](factories.md#feature-builder) for the build controls and
[the feedback guide](getting-started.md#report-a-problem-from-the-alpha-walkthrough)
for what you can safely share if something goes wrong.
