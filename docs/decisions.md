# Decisions

## Defaults (plan section 3)

- Name: `n8n-retrace`. The owner checks PyPI and GitHub for collisions before release.
- Licence: Apache-2.0.
- Distribution: a Python package plus a Docker image.
- Local state: `.retrace/` in the working directory. Git ignores it.
- Demo models: two local tool-calling models (Task 11).

## Development

- Work happens on the branch `v0.1`. The owner decides when it becomes `main`.
- Python 3.12 comes from `py -3.12` on the build machine, because plain `python` is 3.10 there.
- Build backend: `hatchling`. It is used at build time only.

## Added dependencies

- `pyyaml`: reads `prices.yaml` in the report command and the scenario files of the fake model.
