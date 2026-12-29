# Release checklist

For the owner. Nothing here has been pushed, published or posted. The tag `v0.1.0-rc1` is local.

## State of the release candidate

| Check | Result |
|---|---|
| Test suite on a clean clone, Windows and Linux | see the message of the tag |
| Commands of the README against n8n 3.7.6 | `python scripts/check_readme.py` |
| Search for keys and personal data in the whole Git history | nothing found in the files |
| Demo with two real models (Task 11) | done after the tag, see `docs/demo-results.md` |
| CI on GitHub | not run yet, it starts with the first push |

## 1. Decide

- [ ] The tag `v0.1.0-rc1` was set before the demo. Set a new tag on the commit to release, for example `v0.1.0-rc2`, with the same version in `pyproject.toml`. Use its name in the steps below.
- [ ] The author name and e-mail address of every commit become public with the push. To hide the address, change it before the first push. Afterwards it stays in copies.
- [ ] Decide if `PLAN.md` stays in the repository.

## 2. Name

- [ ] No project has the name `n8n-retrace` on PyPI: `https://pypi.org/project/n8n-retrace/` gives "404".
- [ ] No other project has it on GitHub: `https://github.com/search?q=n8n-retrace&type=repositories`.
- [ ] n8n is a trademark of n8n GmbH. Read their rules for the use of the name. The README says that the project is unofficial.

## 3. Licence

- [ ] `LICENSE` is Apache-2.0, and `pyproject.toml` says the same.
- [ ] The dependencies had these licences on 29 December 2026: MIT, BSD, ISC, PSF-2.0, and MPL-2.0 for `certifi`. The package contains none of them. The Docker image contains all of them.
- [ ] The repository contains no n8n code. The workflows in `dev/workflows/` were written for this project. The fixtures are recorded executions of these workflows with invented data.

## 4. Push

```sh
git remote add origin https://github.com/OWNER/n8n-retrace.git
git push -u origin v0.1
```

- [ ] CI is green on Ubuntu and Windows.
- [ ] `v0.1` becomes `main`, or is merged into it.
- [ ] Add the address of the repository to `pyproject.toml`:

```toml
[project.urls]
Repository = "https://github.com/OWNER/n8n-retrace"
```

- [ ] Push the tag: `git push origin v0.1.0-rc1`

## 5. PyPI

Build in a fresh clone, in a virtual environment:

```sh
python -m pip install build twine
python -m build
python -m twine check dist/*
```

- [ ] Look at the list of files before the upload: `python -m tarfile -l dist/n8n_retrace-0.1.0rc1.tar.gz`. It has `src`, `README.md`, `LICENSE`, `pyproject.toml`, `PKG-INFO` and `.gitignore` only.
- [ ] PyPI does not show images with a relative path. Before the build, change the image in the README to `https://raw.githubusercontent.com/OWNER/n8n-retrace/main/docs/images/report-changed-step.png`.
- [ ] Test first: `python -m twine upload --repository testpypi dist/*`
- [ ] Then: `python -m twine upload dist/*`. A version number can be used once only. `pip` installs a release candidate only with `--pre`.
- [ ] Change the install section of the README to `pip install n8n-retrace`.

## 6. Docker image

```sh
docker build -t ghcr.io/OWNER/n8n-retrace:0.1.0-rc1 .
docker run --rm ghcr.io/OWNER/n8n-retrace:0.1.0-rc1 --help
docker push ghcr.io/OWNER/n8n-retrace:0.1.0-rc1
```

- [ ] The image is for the processor type of the build machine only. For ARM too, use `docker buildx build --platform linux/amd64,linux/arm64 --push`.
- [ ] Change the Docker section of the README to the published name.

## 7. Final version

- [ ] Set `version = "0.1.0"` in `pyproject.toml`, commit, tag `v0.1.0`, and repeat steps 4 to 6.

## 8. Announcement

- [ ] Say what the tool counts, and that it does not judge which side is right.
- [ ] Give every percentage with its N, its interval and the noise floor.
- [ ] Say that it was checked with n8n 3.7.6, and link `docs/limits.md`.
- [ ] Do not show reports of real executions. They contain prompts and tool results. `--no-content` leaves these out of the HTML report.
