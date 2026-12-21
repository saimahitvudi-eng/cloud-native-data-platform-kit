# Contributing

Thanks for your interest in improving the Cloud-Native Data Platform Kit.

## Development setup

The core package uses only the Python standard library (Python 3.10+),
so there is nothing to install to run the tests:

```bash
git clone <your-fork-url>
cd cloud-native-data-platform-kit
PYTHONPATH=src python3 -m unittest discover -s tests -v
python3 examples/run_demo.py
```

To install the package and the `cndpk` CLI locally:

```bash
python3 -m pip install -e .
```

## Guidelines

- **Keep the core dependency-light.** New checks should work with the
  standard library; optional integrations belong in `examples/`.
- **Add tests** for every new rule, metric, or CLI path. Tests use
  `unittest` so they run anywhere.
- **Synthetic data only** in examples and tests — never commit real
  customer, employer, or production data.
- **Reports stay JSON-serializable** and decisions stay auditable:
  every check should explain *why* it passed or failed.
- Match the existing style: type hints, docstrings, small functions.

## Pull requests

1. Fork, branch, and make your change with tests.
2. Run the full test suite and the demo before opening the PR.
3. Describe the problem, the change, and how you verified it.
