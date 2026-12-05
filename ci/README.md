# Automatic install test (switched off)

`github-actions-test.yml` runs the installer on a fresh Ubuntu 24.04 machine on GitHub, for free, on every
change: everything except the sign-ins. To switch it on, move it to `.github/workflows/test.yml`. Pushing a
file into `.github/workflows/` needs a GitHub login with the "workflow" permission.
