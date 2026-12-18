# Workflows waiting for a person to move them

These two files are the Airflow host's CI. They are **not active here**: a
workflow only runs from `.github/workflows/`.

They sit in this folder because the GitHub App that pushed this branch has no
`workflows` permission, so its push was refused with:

```
refusing to allow a GitHub App to create or update workflow
`.github/workflows/airflow.yml` without `workflows` permission
```

Rather than drop the work, it is staged here. To activate it:

```bash
git mv .github/workflows-pending/airflow.yml .github/workflows/airflow.yml
mv .github/workflows-pending/release.yml .github/workflows/release.yml
rm -r .github/workflows-pending
git commit -am "ci(airflow): activate the provider gate and the PyPI publish job"
```

`release.yml` is the existing release workflow **plus** an appended
`publish-pypi` job; moving it over the current file is the whole change, and a
diff against `main` before committing will show only that job.

The alternative to moving them by hand is granting the app `workflows`
permission and re-pushing the branch, which needs no file moves.

Neither file runs, and nothing else in this change depends on them, so the
provider package and its tests are complete without this step. What is missing
until it is done is the per-Airflow-version gate on pull requests and the
automatic PyPI upload on release.
