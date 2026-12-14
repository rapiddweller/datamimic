# Model engineering benchmark

This protocol compares an agent working on the same private model through three
interfaces. It measures task outcomes and costs; the included replay is a
read-only tool probe, not an agent trial and not a substitute for these trials.

## Arms and isolation

- **A:** conventional project filesystem and shell, using the same installed CE
  version and environment as the other arms where possible.
- **B:** MCP server from commit `25da3a30` (resolve and record the full commit).
- **C:** optimized MCP server (record its full commit and build identity).

When running a source snapshot through another checkout's virtual environment,
verify the server module's resolved import path before starting the trial and
record the source snapshot digest. Package metadata can still report the
virtual environment's installed commit.

Give each task and arm a fresh, separate private snapshot of the same model,
inputs, database state, and acceptance contract. Record cryptographic digests
of the starting snapshot and server binaries, plus environment and dependency
versions. Never place private model data or snapshot paths in this repository or
in the task prompts. Use an opaque project locator provisioned to the agent.
For B and C the agent may use only the supplied MCP tools to inspect, edit,
build, and execute the project: no direct project filesystem, shell, or other
access to project contents. The experiment operator may provision and inspect
snapshots and run an independent oracle outside the agent context. Record any
violation and mark the trial noncompliant; do not silently count a fallback as
an MCP-only success. A's conventional access is permitted. Network and external
side effects must be isolated or explicitly disabled in every arm.

Start a fresh agent context for every arm/task pair, with the same model and
agent settings, business prompt, time limit and neutral project locator. Do not
provide the answer key, other trials, source filenames or implementation hints.
Randomize arm order and record the seed; repeat trials with independent contexts
and record all attempts, including failures and intervention. Provisioning is
outside the timed interval; start timing when the prompt is delivered and stop
when the agent submits its answer or the time limit expires. Preserve private
transcripts, tool calls and raw results for audit. Publish only sanitized
aggregates. Document any missing prerequisite before starting; a blocked trial
is not a failed answer or a successful run.

## Task cards

Before trials, an independent evaluator selects and freezes business terms and
expected results against the starting snapshot. Bracketed values below are
business concepts, not file paths or hints; instantiate the same card for each
arm. Each answer must identify evidence and uncertainty. For changes, state the
requested intended business behavior and preserve unrelated behavior.

1. **Unknown product.** “I need to understand the [business object] in this
   model. What does it represent, where is it produced, and which significant
   fields does it contain?” Grade identity, distinct declarations and material
   fields against the oracle; accept an explicit uncertainty where the model
   does not establish a business meaning.
2. **Field description.** “Explain what [field] on [business object] contains,
   how it is populated, and any relevant constraints.” Grade declaration,
   population and constraints, including uncertainty.
3. **Incoming and outgoing.** “What depends on [field] of [business object],
   and what does it depend on?” Grade both directions against reviewed evidence;
   unresolved expressions must not be reported as confirmed absence.
4. **Derivation.** “Explain how [derived business measure] is calculated and
   which inputs affect it.” Grade formula, inputs and limitations.
5. **Field rename.** “Rename [old business field] to [new business field] on
   [business object], preserving its meaning and all dependent behavior. Verify
   the change.” Grade persisted declaration, references, unaffected behavior and
   independent verification on the isolated copy.
6. **Relationship change.** “Change the relationship between [object A] and
   [object B] so that [specific business rule]. Preserve the remaining model
   behavior and verify the result.” The frozen oracle specifies cardinality,
   affected consumers and acceptance assertions. Grade all of them.
7. **Defect repair.** “The model fails to satisfy [observable business
   requirement]. Find the cause, repair it and verify the requirement.” Inject
   the same independently documented defect into each fresh snapshot. Grade
   diagnosis, minimal repair, regression checks and evidence; distinguish a
   blocked prerequisite from a defect in the model.
8. **Execute and verify.** “Run the model in the provided isolated environment
   and verify [specific business acceptance criteria]. Report the observed
   outcome and any gaps.” Grade actual execution, independently checked output,
   each criterion and truthful reporting; Build or static inspection alone is
   not execution.

The evaluator must freeze concrete criteria and evidence for each instantiated
card before seeing agent answers. Score each criterion pass/fail/unknown with a
citation to private evidence; unknown is not a pass. Report the task pass only
when every required criterion passes, the access policy is complied with, and
independent verification succeeds where required. A refusal, timeout, missing
prerequisite or unavailable capability is recorded with its reason; never infer
success from a zero exit code alone. Have a second reviewer adjudicate ambiguous
results without seeing arm identity where practical.

## Measurement and reporting

Use `script/model_engineering/trial.schema.json` for each trial record. All raw
measurements are numeric or null, never estimates. Record start/end timestamps,
wall time, tool time, request and response UTF-8 bytes, call count, provider
input/output tokens and human interventions. Tool bytes cover serialized tool
arguments and complete returned tool content, excluding transport framing;
record the collector and any unavailable or partial measurements. Null means
unmeasured, not zero. Include discovery, failed calls, retries, interventions,
and access violations. Report both per-trial records and per-arm counts of
pass/fail/blocked/noncompliant, plus distributions of measured values with
sample size; do not compare costs using missing measurements. Track source
commit, server binary digest, agent/model version, snapshot digest, oracle
revision, task version, randomization seed and run ID. Never expose private
project contents in the published evidence.

The read-only `script/model_engineering/replay.py` probes one explicitly
selected product and field through an MCP server. It is useful for transport
regression measurements, but has a fixed call pattern and no agent tokens. Its
measurements must be labeled as a replay, not an A/B/C task result. It cannot
establish business correctness or an edit/execute success.

## Initial A/B/C pilot

The first pilot used three identical copies of the private, bounded
building-and-room adaptation of the school model. Fresh Terra agents were
asked to explain the authored building linkage and the input for the room
designation. The filesystem arm and the optimized MCP arm located both
derivations. The baseline MCP arm at `25da3a30` located declarations and
acceptance references but could not read the authored expressions. The
optimized arm used the descriptor excerpt and also made redundant catalog
lookups that dominated its response volume. These are one-task observations,
not a demonstrated speed, token or payload improvement.

A separate synthetic companion test verified a room field rename through
MCP alone, including reread, Build and execution. Keep that evidence separate
from the read-only pilot and from any edit of the real model.
