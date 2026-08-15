# Python dependency policy

`base.txt`
: Runtime Python dependencies.

`dev.txt`
: Development/test dependencies and includes `base.txt`.

`lock-win-py312.txt`
: Generated after the first successful S0 install on the Windows/Python 3.12
  reference environment.

Create/update the lock snapshot only from a clean `.venv`:

```cmd
python -m pip freeze > requirements\lock-win-py312.txt
```

Do not hand-edit the generated lock file. Source dependency intent remains in
`base.txt` and `dev.txt`.
