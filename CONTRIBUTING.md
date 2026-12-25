# Contributing

Issues are welcome: a failing test, a simulator version that behaves differently, a gap between a model and the OpenTitan
documentation.

Pull requests are accepted under the Apache License 2.0, section 5 (what you contribute is licensed as the rest of the
repository). Sign off each commit (`git commit -s`, Developer Certificate of Origin, https://developercertificate.org/).

Before you open one:

- run `python3 runner/run.py all` and include its last lines;
- keep the files in `third_party/opentitan/` unchanged (they are checked against `SOURCE.toml`);
- a change of behaviour comes with its requirement (`requirements.toml`), its test (`tests.py`) and the model change.

Support is best effort, without an SLA. No safety or certification support is offered.
