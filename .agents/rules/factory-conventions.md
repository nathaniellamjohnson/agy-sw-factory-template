# SW Factory Repository Conventions

- **Build & Test:** Use Bazel (`bazel build //...`, `bazel test //...`). Keep
  `BUILD.bazel` files minimal and explicit.
- **Version Control:** This is a colocated Git + Jujutsu (`jj`) repository.
  Prefer `jj` commands (`jj status`, `jj diff`, `jj log`) over raw `git`
  mutation commands.
- **Structured Data:** Factory configuration (`factory/config.textproto`),
  task queues (`tasks/queue.textproto`), and test reports
  (`tasks/reports/*.textproto`) conform to `proto/*.proto`.
- **Write Boundaries During Factory Runs:**
  - Implementor modifies `src/` only, and MUST NOT place test files
    (`*_test.*`, `test_*.*`, `*.test.*`, `*.spec.*`) under `src/`.
  - Tester modifies `tests/` only.
  - Neither Implementor nor Tester edits `tasks/`, `factory/`, or `.agents/`.
- **Binary Size Budget:** Avoid committing large binary blobs under `src/`.
  The driver enforces a configurable soft budget (`max_src_binary_bytes` in
  `factory/config.textproto`, default 2 MiB) and emits a warning encouraging
  explicit size budgets or external/cached fetching when exceeded.
