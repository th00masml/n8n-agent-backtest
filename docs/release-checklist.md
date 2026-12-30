# Release checklist

For the owner. The code is public on GitHub. The commits and the tag for 0.1.0 are local until step 1.

## State

| Check | Result |
|---|---|
| Test suite on a clean clone, Windows and Linux | see the message of the tag `v0.1.0` |
| Commands of the README against n8n 3.7.6 | `python scripts/check_readme.py` |
| Search for keys and personal data in the whole Git history | nothing found in the files |
| Demo with two real models | done, see `docs/demo-results.md` |
| CI on GitHub | green on Ubuntu and Windows for 0.1.0rc3 |
| Name | free on PyPI and GitHub on 29 December 2026. Only the first upload shows if PyPI blocks it. |
| Author name and e-mail address in the commits | they stay, they are public on GitHub already |
| Dependencies | MIT, BSD, ISC, PSF-2.0, and MPL-2.0 for `certifi`. The package contains none of them, a Docker image contains all. |

Open: n8n is a trademark of n8n GmbH. Read their rules for the use of the name. The README says that the project is unofficial.

## 1. Push

The image and the links in the README point to the tag, so push the tag together with the branch.

```sh
git push origin v0.1:main v0.1.0
gh repo edit th00masml/n8n-agent-backtest --default-branch main
```

- [ ] CI is green for `main`.
- [ ] The image in the README is visible on GitHub.

## 2. PyPI

Build in a fresh clone of the tag, in a virtual environment:

```sh
git clone --branch v0.1.0 https://github.com/th00masml/n8n-agent-backtest.git release
cd release
python -m pip install build twine
python -m build
python -m twine check dist/*
```

- [ ] Look at the list of files: `python -m tarfile -l dist/n8n_agent_backtest-0.1.0.tar.gz`. It has `src`, `README.md`, `LICENSE`, `pyproject.toml`, `PKG-INFO` and `.gitignore` only.
- [ ] Test first: `python -m twine upload --repository testpypi dist/*`. TestPyPI needs its own account.
- [ ] Then: `python -m twine upload dist/*`. A version number can be used once only.
- [ ] In a new environment, `python -m pip install n8n-agent-backtest` and `n8n-agent-backtest --help` work.

## 3. Docker image, optional

The README builds the image from a clone. To publish one:

```sh
docker buildx build --platform linux/amd64,linux/arm64 -t ghcr.io/th00masml/n8n-agent-backtest:0.1.0 --push .
```

- [ ] Change the Docker section of the README to the published name.

## 4. Announcement

- [ ] Say what the tool counts, and that it does not judge which side is right.
- [ ] Give every percentage with its N, its interval and the noise floor.
- [ ] Say that it was checked with n8n 3.7.6, and link `docs/limits.md`.
- [ ] Do not show reports of real executions. They contain prompts and tool results. `--no-content` leaves these out of the HTML report.

## Next version

- [ ] Change `version` in `pyproject.toml` and the tag in the links of the README. `tests/unit/test_readme.py` checks that they agree.
- [ ] Change the `main` addresses of the README pictures to the new tag.
