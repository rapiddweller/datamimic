# Project structure

Build every local CE dataset as a project directory, even a small one. People
review the files; Build proves them.

```
<project>/
├── datamimic.xml                entry: process comment, seed, clients, memstore, lib loading, ordered includes
├── conf/base.properties         parameters; <env>.env.properties for connection settings
├── model/<nn>_<activity>.xml    generation, one activity per file: 10, 20, 30 …
├── delivery/<nn>_<activity>.xml database and broker writes, checks, exports of stored rows: 90+ (rule 3)
├── data/
│   ├── entity/*.ent.csv         business data and code lists
│   ├── weighting/*.wgt.csv      distributions
│   └── fixtures/*.ent.csv       deliberately chosen cases, such as the rows behind a negative test
├── lib/*.scr.py                 named functions with typed inputs and outputs
├── sql/*.scr.sql                schema, cleanup and delivery SQL (real runs only; Build refuses SQL execute)
├── acceptance/build.json        expectations, product roles, verification
└── README.md                    purpose, process, rule → file table, evidence
```

Every data file inside the project is UTF-8 and uses the default pipe `|` separator.
Convert a comma file before you add it to the project, and set no `separator=` or
`defaultSeparator=` for it. Only a source that reads an external comma file, outside
the project, sets `separator=","`. An `.ent.csv` file has one header row.
A `.wgt.csv` file has no header; each line is `value|weight`.

Leave out folders the task does not need. Keep the entry at `datamimic.xml`.

## Separation rules

1. Business data, code lists and distributions live in `data/`, not as literals
   spread over XML. Deliberately chosen cases live in `data/fixtures/`, never in
   id arithmetic.
2. Clients and the memstore are declared in the entry. Steps never declare
   clients; Build refuses them there. Declare the memstore as `<memstore id="mem"/>`:
   EE ignores the declaration (warning W005) and always provides `mem`, so only
   this id runs in both editions.
3. A `model/` step writes each product to the memstore, and to its file when the
   product is delivered as it is: `target="mem,CSV"`. `delivery/` steps are the only
   ones that write to databases or brokers. A delivery step reads stored rows with
   `<variable source="mem" sourceEntity="<product>" storage="data" distribution="ordered"/>`
   inside the `<generate>` that needs them; without `storage="data"` each record
   gets one row. Add a `<generate source="mem">` product only when a later step
   reads those rows as a product. It needs an identifier role on the producer and a
   foreign-key role on the copy. A copy product that only repeats a product is
   against rule R3 in [model rules](model-rules.md); Build does not refuse it, a review does.
   Name a delivery step after its activity, for example `delivery/91_export.xml`.
   One exception: a check step that writes its check products is a delivery step.
   Number it before the other delivery steps.
4. A calculation over several rows or products is a named function in `lib/` (rules R1 and R2 in
   [model rules](model-rules.md)). The model passes every input in; the function
   returns its decisions and fails loudly when a rule cannot be met.
5. The entry shows the process: one comment line per step, includes in execution
   order, each a literal path such as `<include uri="model/10_customers.xml"/>`.
6. `acceptance/build.json` holds every requirement as an expectation or role. It
   survives edits to the XML, so do not restate requirements elsewhere.

Product names are unique across all files. Includes are literal setup-level paths
inside the project. Build reads the entry with all its steps, so expectations and
`product_roles` may name products of any step.
With `rngSeed`, each included step draws from its own stream, keyed by the seed
and the include path: reordering steps keeps their rows; renaming a step file
changes them. A library that the entry executes keeps one stream for the run;
execute it inside a step to draw from the step stream.

## Finish

Run `datamimic authoring build <project>` and repair until `outcome: "ready"`.
Its `artifact.files` lists every file the proof read with a digest. Write the
README last; Build does not read it, so writing evidence there keeps the proof.
