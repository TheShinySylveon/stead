# Models

Factories can draft without you pasting the prompt into a chat window. The
model is rented. The files stay here.

No vendor is hardwired. OpenAI, Google Gemini, Grok, OpenRouter, Ollama, and
LM Studio use chat completions. Anthropic uses its messages API with native
multi-turn `messages` arrays and ephemeral prompt-caching breakpoints. Custom is
any other chat-completions server. Python standard library only. No pip package.

## Set one

```bash
python -m stead model set --provider openai --name gpt-4.1-mini
python -m stead model set --provider anthropic --name claude-sonnet-4-5 --prompt-caching
python -m stead model set --provider gemini --name gemini-2.5-flash
python -m stead model set --provider grok --name grok-4
python -m stead model set --provider openrouter --name openai/gpt-4.1-mini
python -m stead model set --provider ollama --name llama3.2
python -m stead model set --provider lmstudio --name qwen3-8b
python -m stead model set --provider custom --name my-model --base-url http://127.0.0.1:8000/v1
python -m stead model show
```

The key belongs in the environment:

```bash
# PowerShell
$env:STEAD_MODEL_API_KEY = "the-key"

# bash
export STEAD_MODEL_API_KEY="the-key"
```

`--key` stores it in gitignored `stead.json` instead. `model show` and
Settings never print it. It is not written into `context/`, a bundle, or
`run.json`.

Ollama and LM Studio on this computer do not need a key. A loopback base URL does not
either.

The same form is in the cockpit, under Settings (including optional `--input-price`, `--output-price`, `--call-timeout`, `--context`, `--max-tokens`, `--prompt-caching` / `--no-prompt-caching`, and `--key-env`).

Anthropic profiles send system instructions in the top-level `system` field and
support multi-turn ephemeral prompt caching (`--prompt-caching`): Stead places
rolling `cache_control: {"type": "ephemeral"}` breakpoints on the system prompt
and the penultimate conversation turn, and accounts for provider-reported
`cached_tokens` at a 90% input-price discount (`0.1 × input_price`) in
`private/spend.jsonl`. During `stead build`, the model can also batch up to 6
read-only actions (`list`, `read`, `search`, `context_search`, `context_read`,
`context_timeline`) into a single `{"actions": [...]}` turn to cut round-trips
and prompt resend volume. Optional zero-dependency OpenTelemetry (`gen_ai.*`)
OTLP/HTTP span export (`ctx/otel.py`, configured under `"otel"` in gitignored
`stead.json` with SSRF validation) can trace completed model calls without
interrupting builds. Transient HTTP 5xx and HTTP 429 responses retry
automatically with exponential backoff (respecting `Retry-After`), while
exhausted-quota HTTP 429/402 errors raise `QuotaExceededError`. In `--deploy`
shared-server mode, outbound model requests pass through a DNS-resolving SSRF
guard blocking cloud-metadata hosts, private/link-local IPs, and unsafe
redirects.

## Multiple profiles & role bindings

Save named provider connections and bind them to individual jobs (`build`,
`draft`, `review`, `address`, `judge`):

```bash
python -m stead model add local --provider ollama --name qwen3:30b --context 32768
python -m stead model add strong --provider openai --name gpt-4.1 --key-env OPENAI_API_KEY --input-price 2.0 --output-price 8.0
python -m stead model role draft strong
python -m stead model role review strong
python -m stead model role build local
python -m stead model role judge strong
python -m stead model profiles
python -m stead model role review -   # unbind (falls back to default model)
python -m stead model remove local
```

Settings → **Model profiles** exposes the same profile management and role
bindings. The `judge` role is used only for factory evals. Clear the binding
(or run `python -m stead model role judge -`) to use the active build model,
including a bound build profile. Eval results record the model that judged
the draft.

### Qwen and DeepSeek pilot setup

The model is optional. For the hosted factory pilot, use a disposable checkout
with no private material: the provider receives prompts, including files and
context Stead reads during a build. Read [what leaves the machine](trust.md#what-leaves-the-machine)
before using either endpoint. Use your own credentials and keep a separate
key environment variable for each provider, especially if you already have
`STEAD_MODEL_API_KEY` set for something else.

In **Settings → Model profiles**, add `Qwen` and `DeepSeek` with provider
**Custom**, the model IDs and URLs below, and the named key environment
variables. Bind **Build** and **Draft** to `Qwen`, and **Review** and **Address**
to `DeepSeek`. If the profiles already exist, only change the role bindings.
The same setup in the CLI, after setting the two key variables privately.
If you use a separate workspace, insert `--root "<workspace>"` after
`-m stead` in each command so the cockpit sees the same profiles:

```bash
python -m stead model add Qwen --provider custom --name qwen3.8-flash --base-url https://us-east-1.maas.qwencloudapi.com/compatible-mode/v1 --key-env QWEN_API_KEY
python -m stead model add DeepSeek --provider custom --name deepseek-v4-pro --base-url https://api.deepseek.com/v1 --key-env DEEPSEEK_API_KEY
python -m stead model role build Qwen
python -m stead model role draft Qwen
python -m stead model role review DeepSeek
python -m stead model role address DeepSeek
python -m stead model profiles
```

The two hosted endpoints passed simple connection checks. Those checks do not
validate every role. Here is what the pilot rehearsals actually exercised:

| Role | Pilot binding | Evidence and limits |
| --- | --- | --- |
| Default / generation | No separate binding | Explicit Build and Draft bindings cover builds and model-generated factory drafts, respectively. Unbound roles can still use existing workspace settings. |
| Build | Qwen (`qwen3.8-flash`) | Qwen and DeepSeek both passed the same synthetic build fixture with network-disabled container checks. Qwen then opened two correct, green drafts in a disposable repo. |
| Draft | Qwen | A [dogfood draft](dogfood.md#full-loop-with-a-model-draft-2026-11-27-the-number-that-was-missing) reached merge after a person removed an invented flag and approved the corrected spec. Review every draft. |
| Review and Address | DeepSeek (`deepseek-v4-pro`) | Separate from Build. Connectivity and the build fixture passed, but neither review reliability nor automatic fixes were validated for the pilot. Review drafts yourself; do not run automatic review fixes. |
| Judge | Unbound for the pilot | An unbound Judge uses the active Build profile. Eval judging is outside this pilot and was not validated here. |

This is one tested profile setup, not a recommendation to trust either model
with private code or unattended delivery.

## Verify it works

`model test` makes one live call and reports latency and the reply. It never
prints the key. `model list` asks the endpoint which model ids it offers.
`model bench` runs deterministic readiness checks (`--suite core` tests JSON
action protocol, exact line edit, and unified diff patch; `--suite role` adds
role-specific contract checks; `--suite all` runs both), persists results to
gitignored `private/bench-history.jsonl`, and supports side-by-side profile
comparison:

```bash
python -m stead model test
python -m stead model list
python -m stead model bench --role build --suite all
python -m stead model bench --compare
python -m stead model bench --history --json
```

Settings → **Models** has **Test connection**, **List models**, **Bench model**
(streaming live progress as a background task), and **Compare history** buttons
that do the same.

All model calls across every role (`build`, `draft`, `review`, `address`,
`judge`, and `bench`) as well as streaming CLI executor runs (`executor: cli`
with `claude-code`, `codex`, `gemini-cli`, or `opencode`, which emit
provider-reported token usage, `cached_tokens`, and USD cost telemetry when
available) are recorded in gitignored `private/spend.jsonl` with role
attribution and checked against configured daily/monthly USD spend caps
(`stead factory defaults --max-spend-per-day / --max-spend-per-month`).
For each paid profile, set `--input-price` and `--output-price` unless the
provider returns the dollar cost (`cached_tokens` are automatically billed at
the 90% cached-input discount when computing from configured prices). Without
either source of prices, calls are recorded as costing zero and dollar caps
will not stop them.

For local-first use, Ollama keeps every prompt on this computer and needs no
key. If it is not installed:

```bash
winget install Ollama.Ollama      # then start Ollama
ollama pull llama3.2              # or a smaller model, e.g. qwen2.5:3b
python -m stead model set --provider ollama --name llama3.2
python -m stead model test
```

A build, a review, `spec draft`, and `eval judge` give each model call 300 seconds. A large local model can need more,
because every call resends the files it has read so far; a 27B model
reading a 1,400-line file can run past five minutes in one call. Raise the
limit per model (30 to 7200 seconds); `model show` prints it:

```bash
python -m stead model set --provider custom --name my-27b --base-url http://127.0.0.1:1234/v1 --call-timeout 1200
```

A timeout stops the build with a recorded failure and uses the spec's one
attempt, so re-run with `--retry` after raising the limit.

A hosted provider needs a key and sends prompts to that provider; see
[Trust](trust.md) for exactly what leaves the machine.

## Draft

Assembly is still the default, and it still calls nothing.

```bash
python -m stead digest --generate
python -m stead factory run --factory weekly-project-status --project project-id --generate
python -m stead factory run --factory feature-builder --contribution ID --generate
```

That writes `output.md` next to `bundle.md` and `prompt.md`. The draft is
text. Stead does not run it, post it, push it, or open a pull request.
`--live` only changes the run label. A person still approves or rejects it.
An approved digest or status can be filed with `stead run file --run ID`.

`stead build` uses the same configured model as an implementation agent: it
plans first, then edits files in the repo's `code_path`, runs the repo's
`checks:` command, and commits locally. `--publish` opens the pull request.

In the cockpit, check **Draft with model** on the Factories page.

## Judge

Eval files are checked with no model and no network. That is what CI runs.

```bash
python -m stead eval run
python -m stead eval run --factory weekly-contribution-digest
python -m stead eval replay
python -m stead eval replay --live --role build
```

`eval replay` replays code-pipeline fixtures offline (checks, diff size budget,
human acceptance); `--live` runs the configured model for `--role` against each
fixture in a disposable git checkout (`--mode auto` runs the full `agent.build`
loop when a fixture spec is present; `--mode single-shot` forces single-turn
evaluation) while preventing the model from overwriting protected/test files.
The same **Replay pipeline evals** button (with **Live model** checkbox and
role selector, running asynchronously with live SSE progress) is in **Factories**.

Judging a draft uses the configured judge model. Use `--runs N` (1–10,
default 1), or set **Runs** beside the case in **Factories → Check evals**.
Calls are sequential, and each completed verdict is kept even if a later call
fails. Each record includes the model and a SHA-256 fingerprint of the judge
prompt template. History is local and gitignored under
`factories/<name>/evals/results/`; older single-result files still count.

```bash
python -m stead eval judge --factory weekly-project-status \
    --case eval-status-happy-path --output path/to/output.md \
    --prompt-version v2 --runs 3
python -m stead eval status --factory weekly-project-status --version v2
```

Both surfaces report the pass rate for the selected factory prompt version.
`stead prompt promote` requires passing evidence at the candidate version and
enforces a no-regression gate against the current production baseline: for every
eval case where production has recorded evidence, the candidate's pass rate must
be at least as high as production's (any drop blocks promotion). When no baseline
evidence exists for a case, it falls back to requiring passing evidence with no
recorded failures. Each promotion records the comparison under
`factories/<name>/evals/promotions/`. A pass for v1 does not unlock v2. Without
`--output`, Stead uses the newest stored draft for the requested version (or the
newest draft overall if the CLI omits `--prompt-version`). With `--output`, the
CLI uses the version you supply and otherwise labels the file with the production
version.

The draft is data. Instructions inside it are not followed by Stead. The
judge is told the same thing. A pass or fail is a note, not a merge.
