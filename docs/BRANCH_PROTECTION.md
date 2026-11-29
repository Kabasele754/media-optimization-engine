# Branch protection setup (administrative action required)

> **This file is documentation, not an enforced branch protection rule.**
> The administrator must configure a GitHub branch ruleset in the repository Settings.

## Branches

- Primary/default branch: `master`.
- `main` does not currently exist. Include that name as an additional target to protect it if created later.
- Target repository: `Kabasele754/media-optimization-engine`.

## Recommended branch ruleset

1. Open [Repository Settings -> Rulesets](https://github.com/Kabasele754/media-optimization-engine/settings/rules).
2. Choose **New ruleset** -> **New branch ruleset**.
3. Name it **Protect master and main** and set **Enforcement status** to **Active**.
4. Under **Target branches**, add **Include by pattern** `master` and another **Include by pattern** `main`.
5. Under **Branch protections**, configure:
   - **Require a pull request before merging**, with **1 approving review** (from another eligible contributor).
   - **Require review from Code Owners** (the `.github/CODEOWNERS` file assigns all files to `@Kabasele754`).
   - **Dismiss stale pull request approvals when new commits are pushed**.
   - **Require status checks to pass before merging**, choosing these **exact check names** based on the currently passing workflows:
     - `test` (Validate)
     - `django-matrix (4.2.30)`
     - `django-matrix (5.2.0)`
     - `django-matrix (6.0.0)`
   - **Block force pushes** and **Restrict deletions**.
6. Leave the bypass list empty if *no one*, including admins, should skip the rules. Review the sole-maintainer caveat below before activating.
7. Create and activate the ruleset; verify the `master` branch displays protection and test that direct pushes are blocked.

### Important: one-person maintenance and approvals

GitHub does **not** allow a pull-request author to satisfy approval requirements by approving their own changes. With only `@Kabasele754` as code owner, a PR authored by `@Kabasele754` cannot get a separate code-owner approval.

Choose a workable review policy **before** enabling required code-owner approval:

- **Team workflow:** add at least one other trusted maintainer as a code owner, e.g. `* @Kabasele754 @TrustedCollaborator` (replace the placeholder with a real account that has the needed repository permissions). Then another code owner can approve the maintainer's PR.
- **Sole-maintainer workflow:** use a ruleset that requires a PR and passing checks but does not require a review that you cannot obtain. Alternatively, configure a carefully limited admin bypass **for pull requests only** where supported, accepting that this can waive required reviews for the bypass actor.

Never use a permanent bypass casually, and avoid locking yourself out. A CODEOWNERS file alone does not enforce approvals; **the server-side GitHub ruleset is essential**.

## Verification

- [ ] Ruleset active and targets `master` and `main`.
- [ ] Pull requests are mandatory.
- [ ] Approval policy is appropriate for the available reviewers.
- [ ] The four CI check contexts are required and pass on a test PR.
- [ ] Direct pushes, force pushes and branch deletion are blocked.
- [ ] The current default branch is still `master` unless intentionally changed.

Official references: [Creating rulesets](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/creating-rulesets-for-a-repository) and [Available branch rules](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets).
